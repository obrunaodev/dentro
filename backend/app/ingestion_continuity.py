"""Retain authenticated paused obligations and bind them only to actual active owners."""
import json
import time

from .ingestion_manifest_registry import owner_only
from .ingestion_retirement_selection import assess_selection,_destination_proof
from .ingestion_permissions import _current_grant,require_resource_permission
from .ingestion_resources import immutable_input
from .ingestion_routes import RouteChanged,_lock_routes,capture_routes
from .ingestion_storage import encode,identifier,identity,transaction
from .ingestion_work import lock_association,recover_handoff


def _selection(db,key):
    row=db.execute('SELECT receipt FROM ingestion_retirement_selections WHERE id=?',(key,)).fetchone()
    if row is None:raise ValueError('Unknown authenticated selection')
    receipt=json.loads(row['receipt'])
    if (identity(receipt)!=key or receipt['format_version']!=1 or receipt['proof_revision']!=1
            or receipt['disposition']!='replacement_proven' or receipt['retirement_authorized'] is not False):
        raise ValueError('A positive non-authorizing authenticated inspection is required')
    return receipt


def _routes(db,prior,paused):
    keys=sorted(prior['captured_routes'])
    _lock_routes(db,keys)
    modes={}
    for key in keys:
        row=db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?',(key,)).fetchone()
        if row is None:raise RouteChanged('Continuity ownership is missing')
        modes[key]=dict(row)
    waiting={key:{'mode':'paused' if key in ('shared-resources','catalog-publication') else 'v2',
                  'epoch':value['epoch']+(1 if key in ('shared-resources','catalog-publication') else 0)}
             for key,value in prior['captured_routes'].items()}
    transitioning=all(modes[key]==waiting[key] or key in ('shared-resources','catalog-publication')
                      and modes[key]=={'mode':'v2','epoch':prior['captured_routes'][key]['epoch']+2} for key in keys)
    if not paused and transitioning and any(value['mode']=='paused' for value in modes.values()):
        raise RouteChanged('Continuity is awaiting activation')
    for key in keys:
        expected=prior['captured_routes'][key]
        shared=key in ('shared-resources','catalog-publication')
        offset=1 if paused and shared else 2 if shared else 0
        mode='paused' if paused and shared else 'v2'
        before_modes=('legacy','v2') if key=='catalog-publication' else ('v2',)
        if expected['mode'] not in before_modes or modes[key]!={'mode':mode,'epoch':expected['epoch']+offset}:
            raise RouteChanged('Continuity requires the exact active-paused-active transition')
    return modes


def _origin(db,prior,paused,lock=False):
    origin=prior['origin_resource']['origin_key'];proof=prior['destination']
    row=db.execute('''SELECT o.resource_key,o.observation_id,s.source_id FROM linked_resource_origins o
        JOIN source_observations p ON p.rowid=o.observation_id JOIN source_runs s ON s.id=p.run_id
        WHERE o.origin_key=?'''+(' FOR SHARE OF o,p,s' if lock and hasattr(db,'raw') else ''),(origin,)).fetchone()
    if row is None or row['resource_key']!=proof['resource_key']:raise RouteChanged('Continuity origin changed')
    edge={'legacy_origin_key':origin,'source_id':row['source_id'],'observation_id':row['observation_id'],
          'record_key':proof['record_key'],'record_revision':proof['record_revision']}
    if identity(edge)!=proof['provenance_key']:raise RouteChanged('Continuity provenance changed')
    work=proof['work']+'_requires_rebinding' if paused else proof['work']
    return {'disposition':'destination_evidenced','destination':{**proof,'work':work},
            'source_id':row['source_id'],'observation_id':row['observation_id']}


def _originals(db,prior):
    rows={row['id']:dict(row) for row in db.execute('SELECT * FROM worker_jobs WHERE id IN (?,?) ORDER BY id'+
        (' FOR UPDATE' if hasattr(db,'raw') else ''),(prior['candidate_id'],prior['representative_id']))}
    for key,field in ((prior['candidate_id'],'original_identity'),(prior['representative_id'],'representative_identity')):
        if key not in rows or identity(rows[key])!=prior[field]:raise RouteChanged('Frozen legacy rows changed')


def _paused_destination(db,prior):
    modes=_routes(db,prior,True)
    destination=_origin(db,prior,True)
    proof,reason=_destination_proof(db,{'payload':prior['origin_resource']},destination,allow_paused=True)
    if proof is None:raise RouteChanged(reason)
    for key in ('input_identity','immutable_input_identity','grant_identity'):
        if proof[key]!=prior['destination'][key]:raise RouteChanged('Paused destination evidence changed')
    association=dict(db.execute('SELECT * FROM contest_resources WHERE id=?',(proof['association_id'],)).fetchone())
    job=db.execute('SELECT * FROM worker_jobs WHERE job_key=?'+(' FOR UPDATE' if hasattr(db,'raw') else ''),
                   ('contest_resource:'+association['id'],)).fetchone()
    if job is None or job['state']=='running':raise RouteChanged('Continuity handoff is missing or live')
    _originals(db,prior)
    return modes,destination,proof,association,job


def stage_continuity(repo,selection_id):
    """Journal a verified paused obligation without cancelling or materializing any work."""
    identifier(selection_id);owner_only(repo)
    with repo.connection() as db:prior=_selection(db,selection_id)
    current=assess_selection(repo,prior['manifest_id'],prior['candidate_id'])
    if current['disposition']=='deferred':raise RouteChanged('Frozen selection no longer applies')
    with transaction(repo) as db:
        modes,destination,proof,association,job=_paused_destination(db,prior)
        desired=json.loads(association['desired_input'])
        payload={'format_version':1,'selection_id':selection_id,'paused_routes':modes,
            'source_id':destination['source_id'],'association_id':association['id'],
            'input_core':identity({key:value for key,value in desired.items() if key!='_ingestion_fence'}),
            'generation':association['desired_generation'],'input_fingerprint':association['input_fingerprint'],
            'association_attempts':association['attempts'],'association_max':association['max_attempts'],
            'queue_id':job['id'],'queue_attempts':job['attempts'],'queue_max':job['max_attempts'],
            'resource_raw_revision':db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?',
                                              (proof['resource_key'],)).fetchone()[0]}
        key=identity(payload);now=int(time.time())
        db.execute('INSERT INTO ingestion_destination_continuity VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
            (key,selection_id,destination['source_id'],association['id'],encode(payload),'staged','{}',now,now))
        state=db.execute('SELECT state FROM ingestion_destination_continuity WHERE id=?',(key,)).fetchone()[0]
    return {'obligation_id':key,'status':state,'retirement_authorized':False}


def _obligation(db,key):
    row=db.execute('SELECT * FROM ingestion_destination_continuity WHERE id=?',(key,)).fetchone()
    if row is None:raise ValueError('Unknown continuity obligation')
    body=json.loads(row['payload'])
    if (body['format_version']!=1 or identity(body)!=key or body['selection_id']!=row['selection_id']
            or body['source_id']!=row['source_id'] or body['association_id']!=row['association_id']):
        raise ValueError('Continuity obligation identity mismatch')
    return dict(row),body,_selection(db,row['selection_id'])


def validate_staged_continuity(db,obligation_id):
    """Recheck a staged obligation inside the caller's paused cutover transaction, without authorizing cancellation."""
    identifier(obligation_id)
    if (hasattr(db,'raw') and db.raw.autocommit) or (not hasattr(db,'raw') and not db.in_transaction):
        raise ValueError('Caller must hold a cutover transaction')
    row,body,prior=_obligation(db,obligation_id)
    modes,_,proof,association,job=_paused_destination(db,prior)
    if (row['state']=='blocked' or modes!=body['paused_routes']
            or association['desired_generation']!=body['generation']
            or association['input_fingerprint']!=body['input_fingerprint']
            or association['max_attempts']!=body['association_max']
            or association['attempts']<body['association_attempts']
            or job['id']!=body['queue_id'] or job['max_attempts']!=body['queue_max']
            or job['attempts']<body['queue_attempts']):raise RouteChanged('Staged continuity no longer matches')
    raw=db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?',(proof['resource_key'],)).fetchone()[0]
    if raw!=body['resource_raw_revision']:raise RouteChanged('Continuity raw revision changed')
    locked=db.execute('SELECT * FROM ingestion_destination_continuity WHERE id=?'+(' FOR SHARE' if hasattr(db,'raw') else ''),(obligation_id,)).fetchone()
    if locked is None or locked['state']=='blocked' or any(locked[key]!=row[key] for key in ('payload','selection_id','source_id','association_id')):
        raise RouteChanged('Staged continuity changed during validation')
    return {'obligation_id':obligation_id,'selection_id':body['selection_id'],
            'candidate_id':prior['candidate_id'],'manifest_id':prior['manifest_id'],
            'original_identity':prior['original_identity'],'representative_id':prior['representative_id'],
            'representative_identity':prior['representative_identity'],
            'destination':proof,'retirement_authorized':False}


def _activation_input(db,body,prior):
    row=db.execute('SELECT desired_input FROM contest_resources WHERE id=?',(body['association_id'],)).fetchone()
    if row is None:raise RouteChanged('Continuity association is missing')
    target=json.loads(row['desired_input'])
    if identity({key:value for key,value in target.items() if key!='_ingestion_fence'})!=body['input_core']:
        raise RouteChanged('Continuity input changed')
    # Reuse permission validation before workspace locks, just as normal workers do.
    require_resource_permission(db,target)
    grant=db.execute('SELECT * FROM ingestion_resource_grants WHERE id=?',(prior['destination']['grant_id'],)).fetchone()
    if (grant is None or identity(dict(grant))!=prior['destination']['grant_identity']
            or not _current_grant(db,grant,target['context'])):raise RouteChanged('Continuity grant changed')
    association=lock_association(db,body['association_id'])
    target=json.loads(association['desired_input'])
    if (identity({key:value for key,value in target.items() if key!='_ingestion_fence'})!=body['input_core']
            or association['desired_generation']!=body['generation']
            or association['input_fingerprint']!=body['input_fingerprint']
            or association['max_attempts']!=body['association_max']
            or association['attempts']<body['association_attempts']):raise RouteChanged('Continuity association changed')
    pinned=immutable_input(db,association['resource_key'],target['semantic_generation'])
    state=db.execute('SELECT raw_revision,semantic_generation FROM ingestion_resource_state WHERE resource_key=?',(association['resource_key'],)).fetchone()
    if (state['semantic_generation']!=target['semantic_generation']
            or state['raw_revision']!=body['resource_raw_revision']
            or identity(pinned)!=prior['destination']['immutable_input_identity']):raise RouteChanged('Continuity bytes changed')
    return dict(association),target


def _bind(db,repo,key,body,prior):
    modes=_routes(db,prior,False)
    association,target=_activation_input(db,body,prior)
    destination=_origin(db,prior,False,lock=True)
    target={**target,'_ingestion_fence':capture_routes(db,['shared-resources','source:'+body['source_id']],'v2')}
    job=db.execute('SELECT * FROM worker_jobs WHERE job_key=?'+(' FOR UPDATE' if hasattr(db,'raw') else ''),
                   ('contest_resource:'+association['id'],)).fetchone()
    if (job is None or job['id']!=body['queue_id'] or job['max_attempts']!=body['queue_max']
            or job['attempts']<body['queue_attempts']):
        raise RouteChanged('Continuity queue identity or allowance changed')
    if job['state']=='running':raise RouteChanged('Continuity handoff is live')
    applied=prior['destination']['work']=='applied'
    if not applied:
        if association['state']!='ready' or association['attempts']>=association['max_attempts']:
            raise RouteChanged('Continuity association exhausted or not ready')
        recover_handoff(db,repo,association['id'],target,job)
    db.execute('UPDATE contest_resources SET desired_input=? WHERE id=?',(encode(target),association['id']))
    proof,reason=_destination_proof(db,{'payload':prior['origin_resource']},destination)
    if proof is None:raise RouteChanged(reason)
    result={'status':'bound','routes':modes,'destination':proof,'retirement_authorized':False}
    db.execute("UPDATE ingestion_destination_continuity SET state='bound',result=?,updated_at=? WHERE id=?",
               (encode(result),int(time.time()),key))
    return result


def activate_continuity(repo,obligation_id):
    """Atomically rebind a staged destination to current owners, preserving generations and budgets."""
    identifier(obligation_id)
    with repo.connection() as db:record,body,prior=_obligation(db,obligation_id)
    try:
        with transaction(repo) as db:return _bind(db,repo,obligation_id,body,prior)
    except RouteChanged as error:
        busy=str(error) in ('Continuity handoff is live','Continuity is awaiting activation')
        result={'status':'waiting' if busy else 'blocked','reason':str(error),'retirement_authorized':False}
        with repo.connection() as db:
            db.execute("UPDATE ingestion_destination_continuity SET state=?,result=?,updated_at=? WHERE id=? AND state=? AND result=?",
                ('staged' if busy else 'blocked',encode(result),int(time.time()),obligation_id,record['state'],record['result']))
        return result


def dispatch_continuity(repo,source_ids,limit=100):
    """Inspect one bounded batch of staged obligations for selected active source owners."""
    if not isinstance(source_ids,(list,set,tuple)) or type(limit) is not int or not 1<=limit<=1000:
        raise ValueError('Invalid continuity dispatch bounds')
    sources=sorted({identifier(source) for source in source_ids})
    if not sources:return 0
    with repo.connection() as db:
        modes=[row['mode'] for row in db.execute("SELECT mode FROM ingestion_routes WHERE id IN ('shared-resources','catalog-publication')")]
        if len(modes)!=2 or any(mode!='v2' for mode in modes):return 0
        rows=db.execute("SELECT id FROM ingestion_destination_continuity WHERE state='staged' AND source_id IN ("+
            ','.join('?' for _ in sources)+') ORDER BY updated_at,id LIMIT ?',(*sources,limit)).fetchall()
    for row in rows:activate_continuity(repo,row['id'])
    return len(rows)
