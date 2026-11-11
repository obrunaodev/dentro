"""Expose bounded validation metadata without disclosing document text."""
import hashlib
import json
from collections import Counter
from .page_validation_readers import required_policy
from .document_quality import POLICY_VERSION
from .ingestion_storage import identity


def validation_status(db,row,target,document,blocked=False):
    """Describe current owned-page outcomes; counters never authorize text access."""
    if not isinstance(document,dict) or not isinstance(target,dict) or type(blocked) is not bool:
        raise ValueError('Invalid document progress input')
    if document['media_type']!='application/pdf':return None
    digest=document['sha256'];policy=required_policy(db,digest)
    if policy is None:return None
    meta=db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',(digest,POLICY_VERSION)).fetchone()
    if meta is None:return None
    unit=target['context'].get('unit_locator')
    first,last=(unit['start']['page'],unit['end']['page']) if unit else (1,meta['total_pages'])
    if not 1<=first<=last<=meta['total_pages']:raise ValueError('Invalid progress page range')
    rows=db.execute('''SELECT s.page,d.outcome,d.id FROM page_validation_selections s JOIN page_validation_decisions d
        ON d.id=s.decision_id AND d.candidate_id=s.candidate_id WHERE s.document_sha256=?
        AND s.policy_id=? AND s.page>=? AND s.page<=? ORDER BY s.page''',(digest,policy,first,last)).fetchall()
    pages={r['page']:r['outcome'] for r in rows}
    cached={r['page'] for r in db.execute('SELECT DISTINCT page FROM document_page_versions WHERE digest=? AND page>=? AND page<=?',(digest,first,last))}
    for number in range(first,last+1):pages.setdefault(number,'validation_pending' if number in cached else 'extraction_pending')
    jobs=_current_jobs(db,row,digest,policy,first,last)
    checked=max((job['updated_at'] for job in jobs.values() if job['state']=='succeeded' and job['current_decision']),default=None)
    return summarize({'_pages':pages,'_digest':digest,'_blocked':blocked,
        '_projection':row['desired_generation']!=row['applied_generation'] or target['semantic_generation']!=row['latest_semantic'],
        '_decisions':{r['page']:r['id'] for r in rows},'_generation':[row['desired_generation'],row['applied_generation'],row['latest_semantic']],
        '_policy':policy,'_jobs':jobs,'checked_at':checked})


def _current_jobs(db,row,digest,policy,first,last):
    sources=db.execute('SELECT DISTINCT source_id FROM ingestion_resource_grants WHERE workspace_id=? AND resource_key=? AND unit_key=? AND active=1',
        (row['workspace_id'],row['resource_key'],row['unit_key'])).fetchall()
    slots=[identity({'digest':digest,'page':number,'source':source['source_id']})
        for source in sources for number in range(first,last+1)]
    jobs={}
    # Target slots are indexed and select only current requests; scanning the request history
    # on every open-document refresh would grow with the entire national archive.
    for offset in range(0,len(slots),128):
        batch=slots[offset:offset+128]
        rows=db.execute("""SELECT job.id,job.state,job.available_at,job.attempts,job.updated_at,
            CASE WHEN selected.decision_id IS NULL THEN 0 ELSE 1 END AS current_decision
            FROM page_validation_targets target JOIN page_validation_requests request ON request.id=target.request_id
            JOIN worker_jobs job ON job.job_key='page-validation:' || request.id
            LEFT JOIN page_validation_outbox event ON event.request_id=request.id
            LEFT JOIN page_validation_selections selected ON selected.document_sha256=? AND selected.policy_id=request.policy_id
                AND selected.decision_id=event.decision_id
            WHERE target.slot IN ("""+','.join('?' for _ in batch)+') AND request.policy_id=?',
            (digest,*batch,policy)).fetchall()
        jobs.update((r['id'],dict(r)) for r in rows)
    job=db.execute('SELECT id,state,available_at,attempts,updated_at,0 AS current_decision FROM worker_jobs WHERE job_key=?',
        ('contest_resource:'+row['id'],)).fetchone()
    if job is not None:jobs[job['id']]=dict(job)
    return jobs


def summarize(value):
    """Reduce owned page decisions and recorded work into public progress metadata."""
    if not isinstance(value,dict):raise ValueError('Invalid validation progress')
    counts=Counter(value['_pages'].values())
    state=('boundary_unresolved' if value['_blocked'] else 'validation_rejected' if counts['rejected'] else
           'validation_unresolved' if counts['unresolved'] else 'validation_pending' if counts['validation_pending'] else
           'extraction_pending' if counts['extraction_pending'] else 'projection_pending' if value['_projection'] else 'complete')
    jobs=list(value['_jobs'].values())
    states={job['state'] for job in jobs}
    retries=[job['available_at'] for job in jobs if job['state']=='queued' and job['attempts']>0]
    revision=hashlib.sha256(json.dumps({key:value[key] for key in
        ('_pages','_decisions','_generation','_blocked','_policy')},sort_keys=True).encode()).hexdigest()
    return {**value,'revision':revision,'state':state,
        'queue_state':next((state for state in ('running','queued','dead') if state in states),'idle'),
        'scheduled_retry_at':min(retries) if retries else None,'accepted_pages':counts['accepted'],'rejected_pages':counts['rejected'],
        'unresolved_pages':counts['unresolved'],'pending_pages':counts['validation_pending']+counts['extraction_pending'],
        'total_pages':len(value['_pages']),
        'rejected_page_numbers':sorted(p for p,outcome in value['_pages'].items() if outcome=='rejected'),
        'unresolved_page_numbers':sorted(p for p,outcome in value['_pages'].items() if outcome=='unresolved')}


def combine_status(left,right):
    """Count shared physical pages once while preserving blocked unit status."""
    if left['_digest']!=right['_digest']:return summarize({**right,'_blocked':True})
    return summarize({**right,'_pages':{**left['_pages'],**right['_pages']},
        '_jobs':{**left['_jobs'],**right['_jobs']},'_decisions':{**left['_decisions'],**right['_decisions']},
        '_generation':sorted([left['_generation'],right['_generation']],key=str),
        '_blocked':left['_blocked'] or right['_blocked'],'_projection':left['_projection'] or right['_projection'],
        'checked_at':max(v for v in (left['checked_at'],right['checked_at']) if v is not None)
            if left['checked_at'] is not None or right['checked_at'] is not None else None})
