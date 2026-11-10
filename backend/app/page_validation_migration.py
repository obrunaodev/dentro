"""Preserve legacy evidence and replace obsolete validator jobs in bounded transactions."""
import json
import hashlib
import time

from psycopg.errors import LockNotAvailable

from .ingestion_storage import identity, transaction
from .page_validation_jobs import enqueue_validation_in_transaction
from .page_validation_readers import lock_document_validation
from .page_validation_store import retain_policy, retain_candidate, _hash


def _legacy_reason(row):
    try:
        payload, check = json.loads(row['payload']), json.loads(row['validation'])
    except (ValueError, TypeError):
        return 'legacy_invalid_json'
    if (not isinstance(payload, dict) or type(payload.get('page')) is not int
            or payload['page'] != row['page'] or not isinstance(payload.get('text'), str)
            or not isinstance(check, dict) or type(check.get('accepted')) is not bool):
        return 'legacy_invalid_cache'
    return 'legacy_requires_revalidation' if check['accepted'] else 'legacy_rejected'


def migrate_legacy_pages(repo, limit=32, apply=False):
    """Inspect or archive one resumable cache batch without granting validation authority."""
    if type(limit) is not int or not 1 <= limit <= 128 or type(apply) is not bool:
        raise ValueError('Invalid migration bounds')
    with transaction(repo) as db:
        # One cursor owns a stable ordered pass; changed legacy bytes require a new explicit pass.
        if hasattr(db, 'raw'):
            db.execute("SET LOCAL lock_timeout='2s'")
            db.execute('SELECT pg_advisory_xact_lock(739102053)')
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='validation_legacy_pages'").fetchone()
        after = ['', 0, '', 0] if cursor is None else json.loads(cursor[0])
        rows = db.execute('''SELECT * FROM document_page_versions
            WHERE (digest,page,stage,policy_version)>(?,?,?,?)
            ORDER BY digest,page,stage,policy_version LIMIT ?''', (*after, limit)).fetchall()
        result = [{'id':identity({**{k:row[k] for k in ('digest','page','stage','policy_version','created_at')},
                   'payload_hash':hashlib.sha256(row['payload'].encode()).hexdigest(),
                   'validation_hash':hashlib.sha256(row['validation'].encode()).hexdigest()}), 'document_sha256':row['digest'], 'page':row['page'],
                   'stage':row['stage'], 'reason':_legacy_reason(row)} for row in rows]
        if apply and rows:
            policy = retain_policy(db, 'legacy-unverified-v1', identity({'legacy':True}), 'legacy-no-proof')
            for row, report in zip(rows, result):
                db.execute('''INSERT INTO page_validation_legacy_pages VALUES (?,?,?,?,?,?,?,?,?)
                    ON CONFLICT DO NOTHING''', (report['id'],row['digest'],row['page'],row['stage'],
                    row['policy_version'],policy,row['payload'],row['validation'],report['reason']))
            last = rows[-1]
            db.execute('''INSERT INTO ingestion_repair_cursors VALUES ('validation_legacy_pages',?,?)
                ON CONFLICT(kind) DO UPDATE SET cursor=excluded.cursor,updated_at=excluded.updated_at''',
                (json.dumps([last['digest'],last['page'],last['stage'],last['policy_version']]),int(time.time())))
        return {'applied':apply, 'pages':result, 'batch_full':len(rows)==limit}


def migrate_validation_jobs(repo, policy_id, limit=32, apply=False, after_job=""):
    """Supersede queued old-policy requests without reviving exhausted or leased work."""
    _hash(policy_id)
    if type(limit) is not int or not 1 <= limit <= 128 or type(apply) is not bool:
        raise ValueError('Invalid migration bounds')
    if not isinstance(after_job,str) or len(after_job)>240:
        raise ValueError('Invalid migration cursor')
    with transaction(repo) as db:
        if apply and db.execute('SELECT 1 FROM page_validation_policies WHERE id=?',(policy_id,)).fetchone() is None:
            raise ValueError('Missing migration policy')
        # Inspect a bounded queue slice, including failures, without moving anyone's lease.
        cached=repo._json_field(db,'j.payload','cached_reverify')
        url_cached=repo._json_field(db,'j.payload','cached_url_reverify')
        explicit=repo._json_field(db,'j.payload','explicit_vision_retry')
        rows = db.execute('''SELECT j.*,r.policy_id FROM worker_jobs j
            LEFT JOIN page_validation_requests r ON j.job_key='page-validation:' || r.id
            WHERE j.state IN ('queued','dead') AND ((j.kind='ingestion_validation' AND r.policy_id<>?)
            OR (j.kind='ingestion_gazette_vision' AND (''' + cached + ' IS NOT NULL OR ' + url_cached
            + ' IS NOT NULL) AND ' + explicit + ''' IS NULL))
            AND NOT EXISTS (SELECT 1 FROM page_validation_job_migrations m WHERE m.old_job_id=j.id)
            AND j.id>? ORDER BY j.id LIMIT ?''',(policy_id,after_job,limit)).fetchall()
    reports=[]
    for row in rows:
        if apply:
            # Independent transactions keep an unavailable source from rolling back its peers.
            from .ingestion_routes import RouteChanged
            try:
                with transaction(repo) as db:
                    if hasattr(db,'raw'):
                        db.execute("SET LOCAL lock_timeout='2s'")
                    reports.append(_replace_job(db,repo,dict(row),policy_id))
            except (ValueError, TypeError, KeyError, RouteChanged, LockNotAvailable) as error:
                reports.append({'job_id':row['id'],'reason':'migration_blocked','detail':str(error)})
        else:
            reports.append({'job_id':row['id'],'reason':'old_policy_request',
                            'attempts':row['attempts'],'max_attempts':row['max_attempts']})
    return {'applied':apply,'jobs':reports,'batch_full':len(rows)==limit,
            'next_cursor':rows[-1]['id'] if rows else after_job}


def _replace_job(db, repo, old, policy_id):
    payload=json.loads(old['payload'])
    if old['kind']=='ingestion_gazette_vision':
        request,snapshot=_cached_request(db,old,payload)
    else:
        request=db.execute('SELECT * FROM page_validation_requests WHERE id=?',(payload['request_id'],)).fetchone()
        snapshot=json.loads(request['snapshot'])['input']
    lock_document_validation(db,snapshot['document']['sha256'],exclusive=True)
    suffix=' FOR UPDATE SKIP LOCKED' if hasattr(db,'raw') else ''
    current=db.execute('SELECT * FROM worker_jobs WHERE id=?'+suffix,(old['id'],)).fetchone()
    if current is None or current['state'] not in ('queued','dead') or current['payload']!=old['payload']:
        return {'job_id':old['id'],'reason':'lease_or_payload_changed'}
    old=dict(current)
    candidate=db.execute('SELECT page FROM page_validation_candidates WHERE id=?',(request['candidate_id'],)).fetchone()
    slot=identity({'digest':snapshot['document']['sha256'],'page':candidate[0],'source':payload['source_id']})
    latest=db.execute('SELECT request_id FROM page_validation_targets WHERE slot=?',(slot,)).fetchone()
    latest_policy=None if latest is None else db.execute(
        'SELECT policy_id FROM page_validation_requests WHERE id=?',(latest[0],)).fetchone()[0]
    superseded=(latest is not None and (request['id'] is not None and latest[0]!=request['id']
                 or request['id'] is None and latest_policy==policy_id))
    if superseded:
        db.execute('INSERT INTO page_validation_job_migrations VALUES (?,?,?) ON CONFLICT DO NOTHING',
                   (old['id'],latest[0],'already_superseded_request'))
        db.execute("UPDATE worker_jobs SET state='cancelled',last_error='already_superseded_request',updated_at=? WHERE id=?",
                   (int(time.time()),old['id']))
        return {'job_id':old['id'],'replacement_request_id':latest[0],'reason':'already_superseded_request'}
    selected=db.execute('''SELECT generation FROM page_validation_selections
        WHERE document_sha256=? AND page=(SELECT page FROM page_validation_candidates WHERE id=?)
        AND policy_id=?''',(snapshot['document']['sha256'],request['candidate_id'],policy_id)).fetchone()
    snapshot={**snapshot,'selection_generation':0 if selected is None else selected[0]}
    replacement_key=identity({'candidate':request['candidate_id'],'policy':policy_id,'snapshot':snapshot,
        'source':payload['source_id'],'fence':payload['_ingestion_fence']})
    exists=db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?',('page-validation:'+replacement_key,)).fetchone()
    replacement=enqueue_validation_in_transaction(db,repo,request['candidate_id'],policy_id,snapshot,
                                                 payload['_ingestion_fence'],payload['source_id'])
    target=db.execute('SELECT * FROM worker_jobs WHERE job_key=?'+suffix,('page-validation:'+replacement,)).fetchone()
    # A separately requested replacement owns its existing budget and outcome.
    if exists is None:
        db.execute('''UPDATE worker_jobs SET attempts=?,max_attempts=?,state=?,available_at=?,
            last_error=?,priority=? WHERE id=? AND state='queued' AND attempts=0''',
            (old['attempts'],old['max_attempts'],'dead' if old['state']=='dead' or old['attempts']>=old['max_attempts']
             else 'queued',old['available_at'],old['last_error'],old['priority'],target['id']))
    db.execute('INSERT INTO page_validation_job_migrations VALUES (?,?,?) ON CONFLICT DO NOTHING',
               (old['id'],replacement,'superseded_validation_policy'))
    db.execute("UPDATE worker_jobs SET state='cancelled',last_error='superseded_validation_policy',updated_at=? WHERE id=?",
               (int(time.time()),old['id']))
    return {'job_id':old['id'],'replacement_request_id':replacement,'reason':'superseded_validation_policy'}


def _cached_request(db, old, payload):
    from .ingestion_gazette import _index_context
    if (payload.get('explicit_vision_retry') or not isinstance(payload.get('gazette_repair'),dict)
            or not ('cached_reverify' in payload or 'cached_url_reverify' in payload)):
        raise ValueError('Not an automatic cached verifier')
    number=payload['gazette_repair'].get('page')
    if type(number) is not int or number<1:
        raise ValueError('Invalid cached verifier page')
    index_id=payload['gazette_repair'].get('index_id')
    flag='cached_reverify' if 'cached_reverify' in payload else 'cached_url_reverify'
    suffix='reverify' if flag=='cached_reverify' else 'urlproof'
    version=payload[flag]
    key=f"gazette_vision:{index_id}:{payload.get('generation')}:{number}:{suffix}:{version}"
    if type(version) is not int or version<1 or old['job_key']!=key:
        raise ValueError('Invalid legacy cached verifier identity')
    row=db.execute('SELECT payload FROM gazette_indexing WHERE id=?',(index_id,)).fetchone()
    if row is None:
        raise ValueError('Missing cached verifier edition')
    document=json.loads(row['payload'])['document']
    lock_document_validation(db,document['sha256'],exclusive=True)
    fake={**old,'kind':'ingestion_gazette','job_key':'gazette_index:'+str(index_id),'payload':payload}
    _,edition=_index_context(db,fake,lock_execution=False)
    candidates={}
    for stage in ('native','vision'):
        row=db.execute('''SELECT payload FROM document_page_versions WHERE digest=? AND page=?
            AND stage=? AND policy_version=?''',(document['sha256'],number,stage,edition['native_policy_version'])).fetchone()
        if row is None:
            raise ValueError('Missing retained cached verifier input')
        content=json.loads(row['payload'])
        if not isinstance(content,dict):
            raise ValueError('Invalid retained cached verifier input')
        # Original claims remain in legacy history; they cannot authorize a new candidate.
        content={k:v for k,v in content.items() if k not in ('validation','independent_verification')}
        candidates[stage]=retain_candidate(db,document['sha256'],number,stage,content,
            'legacy-cache-import-v1',identity({'extraction_policy':edition['native_policy_version'],'stage':stage}))
    snapshot={'selection_generation':0,'native_candidate_id':candidates['native'],'document':document,
              'record_key':edition['record_key'],'record_revision':edition['record_revision']}
    return {'id':None,'candidate_id':candidates['vision']},snapshot
