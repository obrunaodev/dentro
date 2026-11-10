"""Hand public CPU checkpoints to the immutable validator without granting acceptance."""
import hashlib
import json
import os
import subprocess
from importlib.metadata import PackageNotFoundError
from pathlib import Path

from .ingestion_routes import RouteChanged
from .ingestion_storage import identity
from .page_validation_jobs import enqueue_validation_in_transaction
from .page_validation_readers import lock_document_validation
from .page_validation_store import retain_candidate, retain_policy
from .document_quality import POLICY_VERSION


class ValidationDependencyUnavailable(RuntimeError):
    """Keep missing validator tools distinct from failed document extraction."""


def prepare_cpu_validation():
    """Identify the installed toolchain outside checkpoint transactions; legacy mode is explicit."""
    mode=os.environ.get('DENTRO_PAGE_VALIDATION_MODE','current')
    if mode not in ('current','legacy'):
        raise ValueError('Invalid page-validation transition mode')
    if mode=='legacy':
        return None
    from .page_validation_policy import runtime_policy_fields
    try:
        fields=runtime_policy_fields()
    except (FileNotFoundError,subprocess.SubprocessError,PackageNotFoundError) as error:
        raise ValidationDependencyUnavailable("Page-validation toolchain unavailable: "+str(error)) from error
    root=Path(__file__).parent
    revision=identity({name:hashlib.sha256((root/name).read_bytes()).hexdigest()
        for name in ('ingestion_cpu.py','ingestion_pdf.py','document_stages.py','pdf_text.py','pdf_ocr.py')})
    return {'policy':fields,'extractor':revision}


def require_cpu_policy(db, digest, runtime):
    """Fence legacy acceptance before interpreting newly produced public pages."""
    if not isinstance(runtime,dict) or set(runtime) not in ({'policy','extractor'},{'policy','extractor','expected_policy'}):
        raise ValueError('Invalid prepared validation runtime')
    # Checkpoint callers already own domain rows; yielding prevents inversion with a validator.
    lock_document_validation(db,digest,exclusive=True,blocking=False)
    policy=retain_policy(db,*runtime['policy'])
    current=db.execute('SELECT policy_id FROM page_validation_requirements WHERE document_sha256=?',(digest,)).fetchone()
    actual=None if current is None else current['policy_id']
    if 'expected_policy' in runtime and actual not in (runtime['expected_policy'],policy):
        raise RouteChanged('Page validation policy changed during extraction')
    changed=db.execute('''INSERT INTO page_validation_requirements VALUES (?,?)
        ON CONFLICT(document_sha256) DO UPDATE SET policy_id=excluded.policy_id
        WHERE page_validation_requirements.policy_id<>excluded.policy_id RETURNING document_sha256''',
        (digest,policy)).fetchone()
    if changed is not None:
        db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1')
        db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
    return policy


def association_validation_context(db, target):
    """Select a current owning record for the exact source and concurso/resource unit."""
    from .ingestion_permissions import _current_grant, require_resource_permission
    require_resource_permission(db,target)
    permission=target['context'].get('permission')
    if not isinstance(permission,dict) or not all(k in permission for k in ('workspace_id','resource_key','unit_key')):
        raise RouteChanged('Page validation requires a qualified public resource permission')
    rows=db.execute('''SELECT * FROM ingestion_resource_grants WHERE workspace_id=? AND resource_key=?
        AND unit_key=? AND source_id=? AND active=1 ORDER BY id''',
        (permission['workspace_id'],permission['resource_key'],permission['unit_key'],target['source_id'])).fetchall()
    for row in rows:
        if _current_grant(db,row,target['context']):
            context={'source_id':row['source_id'],'record_key':row['record_key'],
                'record_revision':row['record_revision'],'_ingestion_fence':target['_ingestion_fence']}
            if 'lead_pdf' in json.loads(row['payload'])['evidence']:
                inspection=db.execute('SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=? AND record_revision=?',
                    (row['source_id'],row['record_key'],row['record_revision'])).fetchone()
                proof=json.loads(inspection['payload'])['lead_pdf']
                if proof['document']['sha256']==target['document']['sha256']:
                    from .ingestion_pdf import _page_result
                    context['opening_preview']=_page_result([json.loads(line) for line in proof['native']['output'].splitlines()],False)
            return context
    raise RouteChanged('Page validation has no current owning source record')


def handoff_cpu_pages(db, repo, document, context, pages, runtime):
    """Retain candidates and durable requests inside the producer's fenced checkpoint."""
    if (not isinstance(document,dict) or not isinstance(context,dict) or not isinstance(pages,list)
            or not 1<=len(pages)<=8 or any(not isinstance(p,dict) or set(p)!= {'stage','page'} for p in pages)):
        raise ValueError('Invalid public CPU validation handoff')
    digest=document['sha256']
    policy=require_cpu_policy(db,digest,runtime)
    for item in pages:
        retained=_retain_cpu_candidate(db,digest,item,runtime)
        if retained is not None:
            _enqueue_cpu_candidate(db,repo,document,context,policy,retained)


def _retain_cpu_candidate(db, digest, item, runtime, allow_model=False):
    stage,content=item['stage'],item['page']
    if not isinstance(content,dict) or type(content.get('page')) is not int or not isinstance(content.get('text'),str):
        raise ValueError('Invalid CPU page candidate content')
    if stage not in ('native','layout','ocr') and not (allow_model and stage=='vision'):
        raise ValueError('CPU handoff cannot authorize model output')
    content={k:v for k,v in content.items() if k not in ('validation','independent_verification','_page_stage')}
    config={'extraction_policy':POLICY_VERSION,'toolchain':runtime['policy'][1]}
    candidate=retain_candidate(db,digest,content['page'],stage,content,runtime['extractor'],identity({**config,'stage':stage}))
    native=content if stage=='native' else _native_content(db,digest,content['page'])
    if native is None:
        db.execute("""INSERT INTO page_validation_ingress_gaps VALUES (?,?,?,?)
            ON CONFLICT(document_sha256,page) DO UPDATE SET reason=excluded.reason,candidate_id=excluded.candidate_id""",
            (digest,content['page'],'native_evidence_missing',candidate))
        return None
    if stage=='native':
        gap=db.execute("""SELECT candidate.id,candidate.stage FROM page_validation_ingress_gaps gap
            JOIN page_validation_candidates candidate ON candidate.id=gap.candidate_id
            WHERE gap.document_sha256=? AND gap.page=?""",(digest,content['page'])).fetchone()
        if gap is not None:
            candidate,stage=gap['id'],gap['stage']
    native_id=retain_candidate(db,digest,content['page'],'native',native,runtime['extractor'],identity({**config,'stage':'native'}))
    return {'candidate_id':candidate,'native_id':native_id,'page':content['page'],'stage':stage}


def _enqueue_cpu_candidate(db, repo, document, context, policy, retained):
    digest=document['sha256']
    selected=db.execute("""SELECT selection.generation,selection.candidate_id,c.stage,d.outcome FROM page_validation_selections selection
        JOIN page_validation_candidates c ON c.id=selection.candidate_id
        JOIN page_validation_decisions d ON d.id=selection.decision_id
        WHERE selection.document_sha256=? AND selection.page=? AND selection.policy_id=?""",(digest,retained['page'],policy)).fetchone()
    stages=('native','layout','ocr','vision')
    if selected is not None and (selected['candidate_id']==retained['candidate_id'] or selected['outcome']=='accepted'
            and stages.index(selected['stage'])>stages.index(retained['stage'])):
        return
    snapshot={'selection_generation':0 if selected is None else selected['generation'],
        'native_candidate_id':retained['native_id'],'document':document,'record_key':context['record_key'],
        'record_revision':context['record_revision']}
    request=enqueue_validation_in_transaction(db,repo,retained['candidate_id'],policy,snapshot,context['_ingestion_fence'],context['source_id'])
    db.execute('DELETE FROM page_validation_ingress_gaps WHERE document_sha256=? AND page=?',(digest,retained['page']))
    return request


def _native_content(db, digest, number):
    row=db.execute("SELECT payload FROM document_page_versions WHERE digest=? AND page=? AND stage='native' AND policy_version=?",
                   (digest,number,POLICY_VERSION)).fetchone()
    if row is None:
        return None
    value=json.loads(row['payload'])
    if not isinstance(value,dict):
        raise ValueError('Invalid retained native evidence')
    return {k:v for k,v in value.items() if k not in ('validation','independent_verification','_page_stage')}


def pin_cpu_policy(db, digest, runtime):
    """Remember the document requirement before CPU computation can race a policy change."""
    if runtime is None:
        return None
    from .page_validation_readers import required_policy
    return {**runtime,'expected_policy':required_policy(db,digest)}


def cached_cpu_candidates(db, repo, digest, context, policy):
    """Find one bounded batch not already selected or requested for this owning record."""
    source=repo._json_field(db,'job.payload','source_id')
    record=repo._json_field(db,'request.snapshot','input','record_key')
    revision=repo._json_field(db,'request.snapshot','input','record_revision')
    return db.execute('''SELECT page,stage,payload FROM (SELECT cache.*,ROW_NUMBER() OVER
        (PARTITION BY cache.page ORDER BY CASE cache.stage WHEN 'ocr' THEN 3 WHEN 'layout' THEN 2 ELSE 1 END DESC) AS rank
        FROM document_page_versions cache WHERE cache.digest=? AND cache.policy_version=?
        AND cache.stage IN ('native','layout','ocr') AND NOT EXISTS (
          SELECT 1 FROM page_validation_selections selected WHERE selected.document_sha256=cache.digest
          AND selected.page=cache.page AND selected.policy_id=?) AND NOT EXISTS (
          SELECT 1 FROM page_validation_requests request JOIN page_validation_candidates candidate ON candidate.id=request.candidate_id
          JOIN worker_jobs job ON job.job_key='page-validation:' || request.id
          WHERE candidate.document_sha256=cache.digest AND candidate.page=cache.page AND request.policy_id=?
          AND '''+source+'=? AND '+record+'=? AND '+revision+'''=CAST(? AS TEXT))) candidates
        WHERE rank=1 ORDER BY page LIMIT 8''',
        (digest,POLICY_VERSION,policy,policy,context['source_id'],context['record_key'],context['record_revision'])).fetchall()


def bootstrap_cpu_validation(repo, job, target, runtime):
    """Adopt cached public CPU text as candidates, without treating old checks as decisions."""
    if runtime is None:
        return
    from .ingestion_storage import transaction
    from .job_queue import verify_lease
    with transaction(repo) as db:
        context=association_validation_context(db,target)
        from .ingestion_work import lock_association
        current=lock_association(db,job['payload']['association_id'])
        desired=json.loads(current['desired_input'])
        if any(desired[k]!=target[k] for k in desired):
            raise RouteChanged('Public validation checkpoint input changed')
        verify_lease(db,job)
        if 'opening_preview' in context:
            from .ingestion_page_plan import retain_page_batch
            from .page_validation_readers import required_policy,selected_pages
            previous=required_policy(db,target['document']['sha256'])
            total=len(context['opening_preview']['pages'])
            existing=selected_pages(db,target['document']['sha256'],previous,1,total) if previous is not None else {}
            intended=retain_policy(db,*runtime['policy'])
            if previous!=intended or len(existing)!=total or any(p['state']!='accepted' for p in existing.values()):
                retain_page_batch(db,target['document']['sha256'],'native',context['opening_preview'])
                handoff_cpu_pages(db,repo,target['document'],context,
                    [{'stage':'native','page':page} for page in context['opening_preview']['pages']],runtime)
                # The preview authorized this handoff before quality fencing. Applying content still waits.
                db.execute("UPDATE contest_resources SET state='waiting',reason='waiting_page_validation' WHERE id=?",(current['id'],))
                db.execute("""UPDATE worker_jobs SET state='cancelled',last_error='waiting_page_validation',
                    attempts=attempts-1,lease_token=NULL,lease_until=NULL WHERE id=?""",(job['id'],))
                return True
        policy=require_cpu_policy(db,target['document']['sha256'],runtime)
        rows=cached_cpu_candidates(db,repo,target['document']['sha256'],context,policy)
        if rows:
            handoff_cpu_pages(db,repo,target['document'],context,
                [{'stage':r['stage'],'page':json.loads(r['payload'])} for r in rows],runtime)
    return False


def pending_page_candidates(db, digest, policy):
    """Wait only for replacements pinned to the still-current selection generation."""
    generation=("(request.snapshot::jsonb #>> '{input,selection_generation}')" if hasattr(db,'raw')
                else "CAST(json_extract(request.snapshot,'$.input.selection_generation') AS TEXT)")
    rows=db.execute('''SELECT DISTINCT candidate.page FROM page_validation_targets target
        JOIN page_validation_requests request ON request.id=target.request_id
        JOIN page_validation_candidates candidate ON candidate.id=request.candidate_id
        JOIN worker_jobs job ON job.job_key='page-validation:' || request.id
        LEFT JOIN page_validation_selections selected ON selected.document_sha256=candidate.document_sha256
          AND selected.page=candidate.page AND selected.policy_id=request.policy_id
        WHERE candidate.document_sha256=? AND request.policy_id=? AND job.state IN ('queued','running','dead')
        AND (selected.candidate_id IS NULL OR selected.candidate_id<>candidate.id)
        AND '''+generation+'''=CAST(COALESCE(selected.generation,0) AS TEXT)''',(digest,policy)).fetchall()
    return {row['page'] for row in rows}
