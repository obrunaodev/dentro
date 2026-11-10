"""Schedule bounded model work only after current-policy CPU decisions."""
import json

from .document_quality import POLICY_VERSION
from .job_queue import JobQueue
from .page_validation_ingress import handoff_cpu_pages,pending_page_candidates
from .page_validation_model import retained_validation_runtime
from .page_validation_readers import required_policy,selected_pages


def model_page(db, repo, document, context):
    """Choose a cached transcription first, advancing retained CPU evidence before fresh inference."""
    digest=document['sha256']
    policy=required_policy(db,digest)
    if policy is None:
        return None
    total=db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                     (digest,POLICY_VERSION)).fetchone()
    if total is None:
        return None
    decisions=selected_pages(db,digest,policy,1,total['total_pages'])
    pending=pending_page_candidates(db,digest,policy)
    rows=db.execute('''SELECT page,stage,payload FROM document_page_versions WHERE digest=? AND policy_version=?
        ORDER BY page,CASE stage WHEN 'vision' THEN 4 WHEN 'ocr' THEN 3 WHEN 'layout' THEN 2 ELSE 1 END DESC''',
        (digest,POLICY_VERSION)).fetchall()
    pages={}
    for row in rows:
        pages.setdefault(row['page'],{})[row['stage']]=row['payload']
    for number,stages in pages.items():
        selected=decisions.get(number)
        if number in pending or selected is not None and selected['state']=='accepted':
            continue
        if 'vision' in stages:
            try:
                cached=json.loads(stages['vision'])
            except (ValueError,TypeError):
                cached=None
            # Malformed legacy output gets one bounded cache job, never a scheduler-wide crash.
            literal={name:cached[name] for name in ('page','text','model','uncertain','vision_regions') if name in cached} if isinstance(cached,dict) else None
            # A model attempt already delivered this exact text under this policy; keep its finite budget.
            if selected is not None and selected['stage']=='vision':
                prior=db.execute('SELECT payload FROM page_validation_candidates WHERE id=?',(selected['candidate_id'],)).fetchone()
                if json.loads(prior['payload'])==literal:
                    continue
            yield {'page':number,'cached':True,'policy':policy}
            continue
        if not {'native','layout','ocr'}.issubset(stages):
            continue
        if selected is None or selected['stage'] not in ('ocr','vision'):
            handoff_cpu_pages(db,repo,document,context,[{'stage':'ocr','page':json.loads(stages['ocr'])}],
                              retained_validation_runtime(db,digest))
            return
        if selected['state']!='unresolved' or selected['reason']=='independent_ocr_not_verified':
            yield {'page':number,'cached':False,'policy':policy}


def schedule_gazette_model(db, repo, index, edition):
    """Queue one stable model or cache-only job per edition, preserving exhausted jobs."""
    prefix='gazette_vision:'+index['id']+':'+str(edition['generation'])+':'
    if db.execute("SELECT 1 FROM worker_jobs WHERE job_key LIKE ? AND state IN ('queued','running') LIMIT 1",(prefix+'%',)).fetchone():
        return
    for choice in model_page(db,repo,edition['document'],edition):
        key=prefix+str(choice['page'])
        payload={'gazette_repair':{'index_id':index['id'],'page':choice['page']},'index_id':index['id'],
                 **{name:edition[name] for name in ('source_id','record_key','record_revision','generation','_ingestion_fence')}}
        if choice['cached']:
            key+=':validation:'+choice['policy']
            payload['cached_validation']=choice['policy']
        if db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?',(key,)).fetchone() is None:
            return JobQueue(repo).enqueue('ingestion_gazette_vision',key,payload,transaction=db)
