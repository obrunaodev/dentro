"""Retire bounded legacy work with an exact, durable cancellation manifest."""
import json
import hashlib
import time

from .ingestion_routes import RouteChanged, _lock_routes, job_route_ids
from .ingestion_storage import identifier, identity, transaction, IngestionContention
from .repository import Repository


DOMAINS = ('catalog-publication', 'shared-resources')


def _legacy_job_filter(db, kinds=None):
    """Select legacy shared-processing kinds without consuming payload bodies."""
    if kinds is None:
        kinds = [row['kind'] for row in db.execute('SELECT DISTINCT kind FROM worker_jobs ORDER BY kind').fetchall()
                 if not row['kind'].startswith('ingestion_') and set(job_route_ids(row['kind'], {})) & set(DOMAINS)]
    if not kinds:
        return '1=0', ()
    protocol = Repository._json_field(db, 'payload', '_ingestion_fence', 'protocol')
    return ("kind IN (" + ','.join('?' for _ in kinds) + ") AND COALESCE(" + protocol + ",'legacy')='legacy'",
            tuple(kinds))


def retire_jobs(repo, migration_id, reason, batch_size=100, *, registration_id=None, continuity_ids=None):
    """Retire only a registered selection backed by current paused continuity proofs."""
    identifier(migration_id)
    if registration_id is None:
        raise ValueError('Retirement requires a registered manifest and P07 continuity IDs; reason-only retirement is disabled')
    identifier(registration_id)
    if (not isinstance(reason,str) or not reason.strip() or len(reason)>1000
            or type(batch_size) is not int or not 1<=batch_size<=1000):
        raise ValueError('Invalid retirement reason or batch size')
    provided={} if continuity_ids is None else continuity_ids
    if not isinstance(provided,dict) or len(provided)>1000:
        raise ValueError('Continuity IDs must map selected candidate IDs to owner-registered obligation IDs')
    provided=dict(provided)
    for candidate,obligation in provided.items():identifier(candidate);identifier(obligation)
    from .ingestion_manifest_registry import owner_only
    from .ingestion_retirement_inputs import retirement_input
    owner_only(repo)
    registered,members=retirement_input(repo,registration_id)
    if not set(provided)<={member['candidate_id'] for member in members}:
        raise ValueError('Continuity candidate absent from registered selection')
    sources=_obligation_sources(repo,provided)
    try:
        return _retire_transaction(repo,'jobs:'+migration_id,reason,batch_size,registered,members,provided,sources)
    except Exception as error:
        # An aborted PostgreSQL transaction must roll back before reporting a safe retry.
        if getattr(error,'sqlstate',None) in ('55P03','40P01','40001','57014'):
            raise IngestionContention('Retirement is busy; retry the same bounded batch') from error
        raise


def _obligation_sources(repo,provided):
    ids=sorted(set(provided.values()))
    if not ids:return []
    with repo.connection() as db:
        rows=db.execute('SELECT id,source_id FROM ingestion_destination_continuity WHERE id IN ('+
                        ','.join('?' for _ in ids)+')',ids).fetchall()
    if {row['id'] for row in rows}!=set(ids):raise ValueError('Unknown continuity obligation')
    return sorted({row['source_id'] for row in rows})


def _maintenance_owners(db,sources):
    _lock_routes(db,[*DOMAINS,*('source:'+source for source in sources)])
    if hasattr(db,'raw'):
        key=int.from_bytes(hashlib.sha256(b'proof-gated-retirement').digest()[:8],'big',signed=True)
        if not db.execute('SELECT pg_try_advisory_xact_lock(?)',(key,)).fetchone()[0]:
            raise IngestionContention('Another retirement batch is active')
    routes={}
    for domain in DOMAINS:
        row=db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?',(domain,)).fetchone()
        if row is None or row['mode']!='paused':raise RouteChanged('Pause both shared-resources and catalog-publication before retiring jobs')
        routes[domain]=row['epoch']
    return routes


def _member_proof(db,member,provided,manifest):
    from .ingestion_continuity import validate_staged_continuity
    from .ingestion_retirement_selection import SUPPORTED_KINDS
    if member['kind'] not in SUPPORTED_KINDS:return None,'unsupported_job_kind'
    if db.execute('SELECT 1 FROM ingestion_retirement_members WHERE representative_id=? LIMIT 1',
                  (member['candidate_id'],)).fetchone():return None,'reserved_representative'
    obligation=provided.get(member['candidate_id'])
    if obligation is None:return None,'continuity_obligation_required'
    try:
        proof=validate_staged_continuity(db,obligation)
    except RouteChanged as error:
        return None,str(error)
    if proof['candidate_id']!=member['candidate_id'] or proof['manifest_id']!=manifest:
        raise ValueError('Continuity obligation belongs to a different selection')
    if any(proof[key]!=member[key] for key in ('original_identity','representative_id','representative_identity')):
        raise ValueError('Continuity obligation does not match frozen original identities')
    return proof,None


def _retire_transaction(repo,key,reason,limit,registered,members,provided,sources):
    from .ingestion_retirement_commit import bind_plan,candidate_batch,cancel_verified,record_outcome,finish_batch
    identifier(key);now=int(time.time())
    with transaction(repo) as db:
        if hasattr(db,'raw'):
            db.execute("SET LOCAL lock_timeout='1000ms'")
            db.execute("SET LOCAL statement_timeout='15000ms'")
        routes=_maintenance_owners(db,sources)
        current=db.execute('SELECT * FROM ingestion_registered_manifests WHERE id=?'+
            (' FOR SHARE' if hasattr(db,'raw') else ''),(registered['id'],)).fetchone()
        if current is None or identity(dict(current))!=identity(registered):raise RouteChanged('Registered selection changed')
        bind_plan(db,key,registered,members,routes,reason,now)
        batch=candidate_batch(db,key,provided,limit)
        decisions=[(member,*_member_proof(db,member,provided,registered['id'])) for member in batch]
        # Proof/workspace/row locks precede the queue lock, as in normal workers.
        # NOWAIT prevents a lock upgrade cycle with a writer waiting on those proof rows.
        if hasattr(db,'raw'):db.execute('LOCK TABLE worker_jobs IN SHARE ROW EXCLUSIVE MODE NOWAIT')
        predicate,args=_legacy_job_filter(db)
        if db.execute("SELECT 1 FROM worker_jobs WHERE ("+predicate+") AND state='running' AND lease_until>? LIMIT 1",(*args,now)).fetchone():
            raise ValueError('Legacy processing and publication leases must drain before retirement')
        for member,proof,why in decisions:
            if proof is None:
                record_outcome(db,key,member,'deferred',{'reason':why},now)
            else:
                cancel_verified(db,key,member,{**proof,'paused_routes':routes,'manifest_digest':registered['digest']},reason,now)
        return finish_batch(db,key,now,[member['candidate_id'] for member in batch])
