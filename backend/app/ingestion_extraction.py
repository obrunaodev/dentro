"""Reconcile owned public PDFs through finite, supervised CPU turns and atomic page checkpoints."""
import json
import sys

from .document_quality import POLICY_VERSION, page_quality
from .ingestion_admission_pool import admit_turn, finish_turn, processing_policy, ready_subject, wait_subject
from .ingestion_controlled_process import run_controlled_process
from .ingestion_page_plan import native_originals, page_plan, retain_page_batch
from .ingestion_page_packets import decode_page_packets
from .ingestion_pdf import archived_pdf_path
from .ingestion_permissions import require_resource_permission
from .ingestion_resources import immutable_input
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import try_lock_admission_pool, locked_row, transaction
from .ingestion_work import (begin_association, complete_association, continue_association,
                             execution_context, fail_association, lock_association)
from .job_queue import Acknowledged, JobQueue, verify_lease
from .pdf_text import ExtractionError
from .ingestion_semantic_layout import semantic_pages

STAGE_KINDS = {'preview': 'ingestion_reconcile', 'native': 'ingestion_reconcile',
               'layout': 'ingestion_layout', 'ocr': 'ingestion_ocr'}


class InputAdvanced(RuntimeError):
    """Yield an admission whose planned input changed before its atomic execution start."""


def reconcile_pdf(repo, job):
    """Process one finite batch; never call a GPU agent or acknowledge generic queue work twice."""
    if 'gazette_repair' in job.get('payload', {}):
        from .ingestion_gazette_repair import repair_gazette_page
        return repair_gazette_page(repo, job)
    if job.get('kind') == 'ingestion_layout' and 'linked_act' in job.get('payload', {}):
        from .ingestion_linked_act_layout import inspect_linked_act_layout
        return inspect_linked_act_layout(repo, job)
    snapshot, target, plan = _snapshot(repo, job)
    if snapshot['state'] == 'suppressed':
        return _ack_suppressed(repo, job, snapshot['id'])
    if snapshot['unit_key'] != 'whole':
        from .ingestion_units import reconcile_isolated_act
        return reconcile_isolated_act(repo, job)
    if target['document']['media_type'] != 'application/pdf':
        from .ingestion_html import reconcile_html
        return reconcile_html(repo, job)
    from .page_validation_ingress import prepare_cpu_validation
    validation_runtime=prepare_cpu_validation()
    if validation_runtime is not None:
        from .page_validation_ingress import pin_cpu_policy
        with repo.connection() as db:
            validation_runtime=pin_cpu_policy(db,target['document']['sha256'],validation_runtime)
        from .page_validation_ingress import bootstrap_cpu_validation
        if bootstrap_cpu_validation(repo,job,target,validation_runtime):
            return Acknowledged('waiting')
        with repo.connection() as db:
            plan=page_plan(db,target['document']['sha256'],semantic_pages(target['context']))
    if plan['stage'] in ('complete', 'waiting'):
        return _cached_completion(repo, job, target['document'], plan)
    if job['kind'] != STAGE_KINDS[plan['stage']]:
        return _handoff_stage(repo, job, plan['stage'])
    path = archived_pdf_path(target['document'])
    subject_payload = {'association_id': snapshot['id'], 'generation': snapshot['desired_generation']}
    subject = ready_subject(repo, 'workspace', snapshot['workspace_id'], subject_payload, target['source_id'], wake_dependency=True)
    try:
        prepared = _prepare_turn(repo, job, subject, snapshot, target, plan)
    except Exception:
        # Preparation is a database boundary; a rejected lease cannot leave phantom readiness at the queue's head.
        wait_subject(repo, subject, subject_payload, 'execution_requires_revalidation')
        raise
    if not prepared['turn']['admitted']:
        return Acknowledged('deferred')
    turn, execution = prepared['turn'], prepared['execution']
    physical_exit = False
    disposition, reason = 'waiting', 'execution_requires_revalidation'
    try:
        output = run_controlled_process(repo, job, turn, [sys.executable, '-m', 'app.ingestion_cpu',
            path, plan['stage'], str(plan['first']), str(plan['count'])])
        physical_exit = True
        if output['receipt']['reason'] not in ('finished', 'deadline'):
            raise ExtractionError('CPU turn cannot checkpoint pages: ' + output['receipt']['reason'])
        batch = _decode_batch(repo, execution['input']['document']['sha256'], plan, output)
        if not batch['pages']:
            raise ExtractionError('CPU turn made no complete page progress: ' + output['receipt']['reason'])
        result, following = _checkpoint(repo, job, execution, plan, batch, validation_runtime)
        disposition = ('finished' if following['stage'] == 'complete' else 'waiting'
                       if following['stage'] in ('waiting', 'layout') else 'ready')
        reason = following.get('reason','waiting_agent_verification') if following['stage'] == 'waiting' else 'waiting_layout_worker' if following['stage'] == 'layout' else None
        return result
    except ExtractionError as error:
        result = fail_association(repo, job, execution['id'], str(error)[:1000])
        disposition = 'failed' if result.outcome == 'failed' else 'waiting'
        reason = str(error)[:1000]
        return result
    finally:
        if physical_exit:
            finish_turn(repo, turn, disposition, reason)


def _snapshot(repo, job):
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid PDF reconciliation job')
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        row = db.execute('SELECT * FROM contest_resources WHERE id=?', (job['payload']['association_id'],)).fetchone()
        if row is None:
            raise ValueError('Unknown PDF association')
        target = json.loads(row['desired_input'])
        require_resource_permission(db, target)
        target = {**target, **immutable_input(db, row['resource_key'], target['semantic_generation'])}
        plan = page_plan(db, target['document']['sha256'], semantic_pages(target['context']))
        if plan['stage'] in STAGE_KINDS:
            policy = processing_policy(db)
            limit = policy['preview_pages'] if plan['stage'] == 'preview' else policy['native_pages'] if plan['stage'] == 'native' else policy['layout_pages']
            plan['count'] = min(plan['count'], limit)
    return dict(row), target, plan


def _ack_suppressed(repo, job, association):
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        current = lock_association(db, association)
        verify_lease(db, job)
        suppressed = current['state'] == 'suppressed'
        db.execute('''UPDATE worker_jobs SET state=?,attempts=attempts-1,
            lease_token=NULL,lease_until=NULL WHERE id=?''',
            ('cancelled' if suppressed else 'queued', job['id']))
    return Acknowledged('suppressed' if suppressed else 'deferred')


def _prepare_turn(repo, job, subject, snapshot, target, plan):
    try:
        with transaction(repo) as db:
            guard_routes(db, job['kind'], job['payload'])
            require_resource_permission(db, target)
            # Admission checks the job lease. Acquire all domain rows first, never a job then a resource.
            try_lock_admission_pool(db)
            locked_row(db, 'ingestion_subjects', 'id', subject)
            current = lock_association(db, snapshot['id'])
            if current['state'] == 'suppressed':
                raise InputAdvanced('PDF work suppressed before CPU admission')
            if current['desired_generation'] != snapshot['desired_generation'] or current['desired_input'] != snapshot['desired_input']:
                raise InputAdvanced('PDF input advanced before CPU admission')
            turn = admit_turn(repo, job, subject, plan['stage'],
                {'digest': target['document']['sha256'], 'policy': POLICY_VERSION,
                 'first': plan['first'], 'count': plan['count']}, connection=db)
            if not turn['admitted']:
                return {'turn': turn}
            execution = begin_association(repo, job, connection=db)
            if execution['generation'] != snapshot['desired_generation'] or execution['input'] != target:
                raise InputAdvanced('PDF input advanced before CPU admission')
        return {'turn': turn, 'execution': execution}
    except InputAdvanced:
        # The rolled-back transaction leaves no admitted child and spends no processing attempt.
        wait_subject(repo, subject, {'association_id': snapshot['id'], 'generation': snapshot['desired_generation']},
                     'execution_requires_revalidation')
        JobQueue(repo).defer(job, 'PDF input advanced before CPU admission', delay=1)
        return {'turn': {'admitted': False}}


def _decode_batch(repo, digest, plan, output):
    packets = decode_page_packets(output['output'], output['complete'])
    if not packets or not isinstance(packets[0], dict):
        raise ExtractionError('CPU turn returned no physical page count')
    total = packets[0].get('total_pages')
    if (type(total) is not int or total < 1 or packets[0].get('first_page') != plan['first']
            or 'total_pages' in plan and plan['total_pages'] != total):
        raise ExtractionError('CPU turn returned conflicting physical page boundaries')
    if plan['first'] > total:
        raise ExtractionError('CPU turn starts beyond its physical page count')
    pages = packets[1:]
    if (len(pages) > plan['count'] or any(not isinstance(page, dict)
            or type(page.get('page')) is not int or page['page'] != plan['first'] + index
            or page['page'] > total or not isinstance(page.get('text'), str) for index, page in enumerate(pages))):
        raise ExtractionError('CPU turn exceeded or reordered its admitted page batch')
    with repo.connection() as db:
        originals = {} if plan['stage'] in ('preview', 'native') else native_originals(db, digest, plan['first'], plan['count'])
    stage = 'native' if plan['stage'] == 'preview' else plan['stage']
    validated = [{**page, 'validation': page_quality(page, stage, originals.get(page['page']))} for page in pages]
    return {'total_pages': total, 'pages': validated}


def _checkpoint(repo, job, execution, plan, batch, validation_runtime=None):
    digest = execution['input']['document']['sha256']
    with transaction(repo) as db:
        execution_context(db, job, execution['id'])
        retain_page_batch(db, digest, plan['stage'], batch)
        if validation_runtime is not None:
            from .page_validation_ingress import association_validation_context, handoff_cpu_pages
            context=association_validation_context(db,execution['input'])
            handoff_cpu_pages(db,repo,execution['input']['document'],context,
                [{'stage':'native' if plan['stage']=='preview' else plan['stage'],'page':page} for page in batch['pages']],validation_runtime)
        following = page_plan(db, digest, semantic_pages(execution['input']['context']))
        if following['stage'] == 'complete':
            result = complete_association(repo, job, execution['id'],
                {'digest': digest, 'validation_policy': POLICY_VERSION, 'validation': following}, connection=db)
        else:
            waiting = following.get('reason','waiting_agent_verification') if following['stage'] == 'waiting' else None
            result = continue_association(repo, job, execution['id'],
                STAGE_KINDS.get(following['stage'], 'ingestion_reconcile'), waiting, connection=db)
    return result, following


def _cached_completion(repo, job, document, plan):
    with transaction(repo) as db:
        execution = begin_association(repo, job, connection=db)
        if execution['input']['document'] != document:
            raise InputAdvanced('Cached PDF input advanced before completion')
        plan = page_plan(db, document['sha256'], semantic_pages(execution['input']['context']))
        if plan['stage'] == 'complete':
            return complete_association(repo, job, execution['id'],
                {'digest': document['sha256'], 'validation_policy': POLICY_VERSION, 'validation': plan}, connection=db)
        return continue_association(repo, job, execution['id'], 'ingestion_reconcile',
                                    plan.get('reason','waiting_agent_verification'), connection=db)


def _handoff_stage(repo, job, stage):
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        verify_lease(db, job)
        db.execute('''UPDATE worker_jobs SET kind=?,state='queued',attempts=attempts-1,
            lease_token=NULL,lease_until=NULL WHERE id=?''', (STAGE_KINDS[stage], job['id']))
    return Acknowledged('deferred')
