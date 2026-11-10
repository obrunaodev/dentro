"""Retain literal model output and pass it through the same independent validator as CPU text."""
import hashlib
import json
import os
import time

from .document_quality import POLICY_VERSION
from .ingestion_storage import identity,transaction
from .job_queue import verify_lease
from .page_validation_ingress import require_cpu_policy,_retain_cpu_candidate,_enqueue_cpu_candidate
from .page_validation_store import _hash


def retained_validation_runtime(db, digest):
    """Read the exact already-required immutable policy for a cache-only handoff."""
    _hash(digest)
    row=db.execute('''SELECT p.id,p.payload FROM page_validation_requirements r
        JOIN page_validation_policies p ON p.id=r.policy_id WHERE r.document_sha256=?''',(digest,)).fetchone()
    if row is None:
        raise ValueError('Model handoff requires a current validation policy')
    value=json.loads(row['payload'])
    if identity(value)!=row['id']:
        raise ValueError('Validation policy content changed')
    return {'policy':(value['validator_revision'],value['options_sha256'],value['dependency_contract_revision']),
            'extractor':'vision-literal-v1','expected_policy':row['id']}


def _retain_history(db, digest, page, payload, validation, created_at):
    if not isinstance(payload,str) or not isinstance(validation,str):
        raise ValueError('Model history must preserve serialized source evidence')
    key=identity({'digest':digest,'page':page,'payload':hashlib.sha256(payload.encode()).hexdigest(),
                  'validation':hashlib.sha256(validation.encode()).hexdigest()})
    db.execute('INSERT INTO page_validation_model_history VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING',
               (key,digest,page,payload,validation,created_at))


def handoff_model_page(db, repo, job, document, context, page, runtime):
    """Commit literal text, rejected history, validator request and producer acknowledgement together."""
    if (not isinstance(page,dict) or type(page.get('page')) is not int or page['page']<1
            or not isinstance(page.get('text'),str) or not 1<=len(page['text'].encode())<=512*1024
            or not isinstance(page.get('model'),str) or not page['model'] or type(page.get('uncertain')) is not bool):
        raise ValueError('Malformed retained model transcription')
    verify_lease(db,job)
    digest=document['sha256']
    policy=require_cpu_policy(db,digest,runtime)
    previous=db.execute("SELECT payload,validation,created_at FROM document_page_versions WHERE digest=? AND page=? AND stage='vision' AND policy_version=?",
                        (digest,page['page'],POLICY_VERSION)).fetchone()
    if previous is not None:
        _retain_history(db,digest,page['page'],previous['payload'],previous['validation'],previous['created_at'])
    encoded=json.dumps(page,ensure_ascii=False,allow_nan=False)
    check=json.dumps({'accepted':False,'stage':'vision','reason':'waiting_page_validation'})
    _retain_history(db,digest,page['page'],encoded,check,int(time.time()))
    db.execute("""INSERT INTO document_page_versions VALUES (?,?, 'vision',?,?,?,?)
        ON CONFLICT(digest,page,stage,policy_version) DO UPDATE SET payload=excluded.payload,
        validation=excluded.validation,created_at=excluded.created_at""",
        (digest,page['page'],POLICY_VERSION,encoded,check,int(time.time())))
    literal={k:page[k] for k in ('page','text','model','uncertain')}
    if 'vision_regions' in page:
        if type(page['vision_regions']) is not int or page['vision_regions'] not in (1,2,4):
            raise ValueError('Invalid retained model region count')
        literal['vision_regions']=page['vision_regions']
    retained=_retain_cpu_candidate(db,digest,{'stage':'vision','page':literal},
                                   {**runtime,'extractor':'vision-literal-v1'},allow_model=True)
    if retained is None:
        return _ack(db,job,'dead','native_evidence_missing')
    selected=db.execute('''SELECT d.outcome,d.reason FROM page_validation_selections s JOIN page_validation_decisions d
        ON d.id=s.decision_id WHERE s.document_sha256=? AND s.page=? AND s.policy_id=?''',
        (digest,page['page'],policy)).fetchone()
    request=None if selected is not None and selected['outcome']=='accepted' and not job['payload'].get('explicit_vision_retry') else \
        _enqueue_cpu_candidate(db,repo,document,context,policy,retained)
    if request is None:
        db.execute('DELETE FROM page_validation_model_deliveries WHERE job_id=?',(job['id'],))
        accepted=selected is not None and selected['outcome']=='accepted'
        return _ack(db,job,'succeeded' if accepted else 'dead','already_validated' if accepted else 'cached_vision_unverified')
    db.execute('''INSERT INTO page_validation_model_deliveries VALUES (?,?,0) ON CONFLICT(job_id)
        DO UPDATE SET request_id=excluded.request_id,delivered=0''',(job['id'],request))
    return _ack(db,job,'succeeded','waiting_page_validation')


def _ack(db, job, state, reason):
    from .job_queue import Acknowledged
    db.execute('''UPDATE worker_jobs SET state=?,last_error=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?''',
               (state,reason,int(time.time()),job['id']))
    return Acknowledged(reason)


def dispatch_model_validation_results(repo, limit=32):
    """Reflect validator outcomes on completed producer jobs without displacing a live explicit retry."""
    if type(limit) is not int or not 1<=limit<=128:
        raise ValueError('Invalid model result delivery bound')
    with transaction(repo) as db:
        rows=db.execute('''SELECT m.job_id,m.request_id,j.state,j.payload,j.attempts,j.max_attempts,d.id AS decision_id,d.outcome,d.reason,v.state AS verifier_state,v.last_error
            FROM page_validation_model_deliveries m JOIN worker_jobs j ON j.id=m.job_id
            JOIN worker_jobs v ON v.job_key='page-validation:' || m.request_id
            LEFT JOIN page_validation_outbox o ON o.request_id=m.request_id
            LEFT JOIN page_validation_decisions d ON d.id=o.decision_id
            WHERE m.delivered=0 AND j.state NOT IN ('queued','running')
            AND (d.id IS NOT NULL OR v.state IN ('dead','cancelled')) ORDER BY m.job_id LIMIT ?''',(limit,)).fetchall()
        for row in rows:
            reason='model_validated' if row['outcome']=='accepted' else 'vision_unverified:'+str(row['reason'] or row['last_error'])
            state='succeeded' if row['outcome']=='accepted' else 'dead'
            payload=json.loads(row['payload'])
            if _refine_regions(db,row,payload):
                state,reason='queued','vision_smaller_regions_required'
            db.execute("""UPDATE worker_jobs SET state=?,last_error=?,payload=?,available_at=?,updated_at=?
                WHERE id=? AND state='succeeded'""",
                (state,reason[:1000],json.dumps(payload,ensure_ascii=False),int(time.time()),int(time.time()),row['job_id']))
            db.execute('UPDATE page_validation_model_deliveries SET delivered=1 WHERE job_id=? AND request_id=?',
                       (row['job_id'],row['request_id']))
    return len(rows)


def _refine_regions(db, result, payload):
    # A cache check can use GPU crops only after an operator explicitly requests fresh inference.
    cached=payload.get('cached_only') is True or any(name in payload for name in ('cached_reverify','cached_url_reverify','cached_validation'))
    if (os.environ.get('DENTRO_VISION_VERIFY_REGIONS')!='1' or result['state']!='succeeded'
            or result['outcome']=='accepted' or result['attempts']>=result['max_attempts']
            or result['decision_id'] is None or cached and payload.get('explicit_vision_retry') is not True):
        return False
    current=db.execute('SELECT 1 FROM page_validation_selections WHERE decision_id=?',(result['decision_id'],)).fetchone()
    if current is None:
        return False
    number=payload['page'] if 'page' in payload else payload['gazette_repair']['page']
    parts=payload.get('vision_parts',{}).get(str(number),1)
    if type(parts) is not int or parts not in (1,2,4):
        raise ValueError('Invalid retained model crop count')
    if parts==4:
        return False
    payload['vision_parts']={**payload.get('vision_parts',{}),str(number):parts*2}
    payload['explicit_vision_retry']=True
    return True
