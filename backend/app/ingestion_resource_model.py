"""Bound whole-resource model fallback by association generation and current source proof."""
import json

from .document_quality import POLICY_VERSION
from .ingestion_resources import immutable_input
from .ingestion_routes import guard_routes,RouteChanged
from .ingestion_storage import transaction
from .ingestion_work import lock_association,_require_association_permission
from .job_queue import JobQueue,verify_lease,Acknowledged
from .page_validation_ingress import association_validation_context,prepare_cpu_validation,pin_cpu_policy
from .page_validation_model import handoff_model_page


def schedule_resource_model(db, repo, association, target):
    """Schedule one finite page attempt without restarting an exhausted model job."""
    from .ingestion_model_schedule import model_page
    if association['unit_key']!='whole' or target['document']['media_type']!='application/pdf':
        return
    context=association_validation_context(db,target)
    prefix='resource_vision:'+association['id']+':'+str(association['desired_generation'])+':'
    active=db.execute("SELECT id FROM worker_jobs WHERE job_key LIKE ? AND state IN ('queued','running') LIMIT 1",(prefix+'%',)).fetchone()
    if active is not None:
        return active['id']
    for choice in model_page(db,repo,target['document'],context):
        key=prefix+str(choice['page'])+(':validation:'+choice['policy'] if choice['cached'] else '')
        if db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?',(key,)).fetchone() is not None:
            continue
        payload={'association_id':association['id'],'generation':association['desired_generation'],
                 'page':choice['page'],'input_fingerprint':association['input_fingerprint'],
                 'cached_only':choice['cached'],'validation_policy':choice['policy'],'source_id':target['source_id'],'_ingestion_fence':target['_ingestion_fence']}
        return JobQueue(repo).enqueue('ingestion_resource_vision',key,payload,transaction=db)


def _context(db, job):
    if not isinstance(job,dict) or job.get('kind')!='ingestion_resource_vision' or not isinstance(job.get('payload'),dict):
        raise ValueError('Invalid resource model task')
    payload=job['payload']
    if (type(payload.get('generation')) is not int or payload['generation']<1
            or type(payload.get('page')) is not int or not 1<=payload['page']<=10000
            or type(payload.get('cached_only')) is not bool):
        raise ValueError('Invalid resource model input')
    key='resource_vision:'+payload['association_id']+':'+str(payload['generation'])+':'+str(payload['page'])
    if payload['cached_only']:
        key+=':validation:'+payload['validation_policy']
    if job['job_key']!=key:
        raise ValueError('Invalid resource model task identity')
    guard_routes(db,job['kind'],job['payload'])
    association=lock_association(db,job['payload']['association_id'])
    _require_association_permission(db,association['id'])
    verify_lease(db,job)
    if (association['desired_generation']!=job['payload']['generation']
            or association['input_fingerprint']!=job['payload']['input_fingerprint']
            or association['state'] in ('suppressed','failed')):
        raise RouteChanged('Model association input changed')
    target=json.loads(association['desired_input'])
    target={**target,**immutable_input(db,association['resource_key'],target['semantic_generation'])}
    if target['_ingestion_fence']!=job['payload']['_ingestion_fence']:
        raise RouteChanged('Model source ownership changed')
    from .page_validation_readers import required_policy
    if required_policy(db,target['document']['sha256'])!=job['payload']['validation_policy']:
        raise RouteChanged('Model validation policy changed')
    number=job['payload']['page']
    if type(number) is not int or not 1<=number<=10000:
        raise ValueError('Invalid model page')
    rows=db.execute('''SELECT stage,payload,validation FROM document_page_versions
        WHERE digest=? AND policy_version=? AND page=? ORDER BY stage''',
        (target['document']['sha256'],POLICY_VERSION,number)).fetchall()
    return target,association_validation_context(db,target),[dict(row) for row in rows]


def resource_model_page(repo, job):
    """Checkpoint model output only while its original lease, source and input remain current."""
    from .ingestion_model_pages import _require_cpu_failure,_vision_available
    runtime=prepare_cpu_validation()
    with transaction(repo) as db:
        target,context,rows=_context(db,job)
        runtime=pin_cpu_policy(db,target['document']['sha256'],runtime)
        cached=next((json.loads(row['payload']) for row in rows if row['stage']=='vision'),None)
        if cached is not None and not job['payload'].get('explicit_vision_retry'):
            return handoff_model_page(db,repo,job,target['document'],context,cached,runtime)
        if job['payload']['cached_only'] and not job['payload'].get('explicit_vision_retry'):
            raise ValueError('Cached model transcription is unavailable')
        _require_cpu_failure(db,target['document']['sha256'],job['payload']['page'],rows)
    if not _vision_available(repo,job):
        return Acknowledged('waiting_vision_dependency')
    from .document_stages import transcribe_vision_page
    from .ingestion_pdf import archived_pdf_path
    page=transcribe_vision_page(archived_pdf_path(target['document']),job['payload']['page'],
         parts=job['payload'].get('vision_parts',{}).get(str(job['payload']['page']),1))
    with transaction(repo) as db:
        current,context,current_rows=_context(db,job)
        if current!=target or current_rows!=rows:
            raise RouteChanged('Model resource evidence changed during transcription')
        return handoff_model_page(db,repo,job,target['document'],context,page,runtime)
