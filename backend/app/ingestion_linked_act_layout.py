"""Inspect linked-act PDF pages in small, supervised CPU-only layout turns."""
import json
import sys
import time

from .document_quality import POLICY_VERSION
from .ingestion_admission_pool import admit_turn, abandon_unlaunched_turn, finish_turn, ready_subject, wait_subject
from .ingestion_controlled_process import run_controlled_process
from .ingestion_recovery_budget import reserve_recovery
from .ingestion_extraction import _decode_batch
from .ingestion_linked_act_preview import _finish_preview, _require_preview
from .ingestion_page_plan import retain_page_batch
from .ingestion_pdf import archived_pdf_path
from .ingestion_record_context import record_context
from .ingestion_routes import RouteChanged
from .ingestion_storage import encode, identity, transaction
from .job_queue import Acknowledged


def inspect_linked_act_layout(repo, job):
    """Repair at most two pages and retain no ownership from the preview alone."""
    from .page_validation_ingress import prepare_cpu_validation, handoff_cpu_pages
    validation_runtime=prepare_cpu_validation()
    context = record_context(repo, job)
    preview = job['payload']['linked_act']
    if preview.get('phase') != 'layout':
        raise RouteChanged('Linked act layout stage changed')
    document = preview['document']
    path = archived_pdf_path(document)
    plan,validation_runtime=_prepare_layout_validation(repo,job,context,document,validation_runtime)
    if plan is not None and plan.get('state')=='needs_native':
        return _return_to_native(repo,job,context)
    if plan is not None and plan.get('state')=='waiting':
        from .job_queue import JobQueue
        JobQueue(repo).defer(job,'waiting_page_validation',delay=30)
        return Acknowledged('waiting_page_validation')
    if plan is None:
        return _finish_qualification(repo, job, context)
    if plan.get('state') == 'rejected':
        return _finish_preview(repo, job, context, 'linked_act_layout_unreadable')
    subject_payload = {'source_id': context['source_id'], 'record_key': context['record_key'],
        'revision': context['record_revision'], 'linked_act': identity(preview['proof']), 'sha256': document['sha256']}
    subject = ready_subject(repo, 'inspection', identity(subject_payload), subject_payload, context['source_id'], wake_dependency=True)
    try:
        turn = admit_turn(repo, job, subject, 'layout', {'digest': document['sha256'], 'policy': POLICY_VERSION,
            'first': plan['first'], 'count': plan['count']}, max_seconds=30)
    except Exception:
        wait_subject(repo, subject, subject_payload, 'linked_act_requires_revalidation')
        raise
    if not turn['admitted']:
        return Acknowledged('deferred')
    receipt, disposition = None, 'waiting'
    try:
        if not reserve_recovery(repo, job, context, seconds=turn['seconds']):
            disposition = 'finished'
            return _finish_preview(repo, job, context, 'linked_act_recovery_budget_exhausted')
        output = run_controlled_process(repo, job, turn, [sys.executable, '-m', 'app.ingestion_cpu',
            path, 'layout', str(plan['first']), str(plan['count'])])
        receipt = output['receipt']
        if receipt['reason'] not in ('finished', 'deadline'):
            disposition = 'finished'
            return _finish_preview(repo, job, context, 'linked_act_layout_unreadable')
        batch = _decode_batch(repo, document['sha256'], plan, output)
        if not batch['pages']:
            disposition = 'finished'
            return _finish_preview(repo, job, context, 'linked_act_layout_unreadable')
        with transaction(repo) as db:
            _require_preview(db, job, context)
            retain_page_batch(db, document['sha256'], 'layout', batch)
            if validation_runtime is not None:
                handoff_cpu_pages(db,repo,document,{**context,'_ingestion_fence':job['payload']['_ingestion_fence']},
                    [{'stage':'layout','page':p} for p in batch['pages']],validation_runtime)
            following = _next_layout(db, document['sha256'])
            if following is not None and following.get('state') != 'rejected':
                db.execute("""UPDATE worker_jobs SET state='queued',attempts=0,available_at=?,updated_at=?,
                    lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?""",
                    (int(time.time()), int(time.time()), job['id']))
        if following is None:
            disposition = 'finished'
            return _finish_qualification(repo, job, context)
        if following.get('state') == 'rejected':
            disposition = 'finished'
            return _finish_preview(repo, job, context, 'linked_act_layout_unreadable')
        return Acknowledged('linked_act_layout_continued')
    finally:
        if receipt is not None:
            finish_turn(repo, turn, disposition, None if disposition == 'finished' else 'waiting_layout_worker')
        else:
            abandon_unlaunched_turn(repo, job, turn, disposition, 'linked_act_requires_revalidation')


def _prepare_layout_validation(repo, job, context, document, validation_runtime):
    from .page_validation_ingress import handoff_cpu_pages
    with transaction(repo) as db:
        _require_preview(db, job, context)
        from .page_validation_ingress import pin_cpu_policy
        validation_runtime=pin_cpu_policy(db,document['sha256'],validation_runtime)
        if validation_runtime is not None:
            from .page_validation_readers import required_policy,selected_pages
            policy=required_policy(db,document['sha256'])
            if policy is None:
                from .page_validation_ingress import require_cpu_policy
                policy=require_cpu_policy(db,document['sha256'],validation_runtime)
                native=db.execute("SELECT payload FROM document_page_versions WHERE digest=? AND policy_version=? AND stage='native' ORDER BY page LIMIT 8",
                    (document['sha256'],POLICY_VERSION)).fetchall()
                if native:
                    handoff_cpu_pages(db,repo,document,{**context,'_ingestion_fence':job['payload']['_ingestion_fence']},
                        [{'stage':'native','page':json.loads(row['payload'])} for row in native],validation_runtime)
            decisions=selected_pages(db,document['sha256'],policy,1,8)
            rows=db.execute("SELECT page,payload FROM document_page_versions WHERE digest=? AND policy_version=? AND stage='layout' ORDER BY page LIMIT 8",
                            (document['sha256'],POLICY_VERSION)).fetchall()
            ready=[row for row in rows if row['page'] in decisions]
            if ready:
                handoff_cpu_pages(db,repo,document,{**context,'_ingestion_fence':job['payload']['_ingestion_fence']},
                    [{'stage':'layout','page':json.loads(row['payload'])} for row in ready],validation_runtime)
        plan = _next_layout(db, document['sha256'])
    return plan,validation_runtime


def _next_layout(db, digest):
    metadata = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                          (digest, POLICY_VERSION)).fetchone()
    if metadata is None:
        from .page_validation_readers import required_policy
        if required_policy(db,digest) is not None:
            return {'state':'needs_native'}
        raise ValueError('Linked act requires a verified bounded physical page count')
    if not 1 <= metadata['total_pages'] <= 8:
        raise ValueError('Linked act requires a verified bounded physical page count')
    total = metadata['total_pages']
    rows = db.execute("""SELECT page,validation FROM document_page_versions WHERE digest=? AND policy_version=?
        AND stage='layout' ORDER BY page""", (digest, POLICY_VERSION)).fetchall()
    existing = {row['page']: json.loads(row['validation']) for row in rows}
    from .page_validation_readers import required_policy,selected_pages
    policy=required_policy(db,digest)
    if policy is not None:
        native=db.execute("SELECT page FROM document_page_versions WHERE digest=? AND policy_version=? AND stage='native' ORDER BY page",(digest,POLICY_VERSION)).fetchall()
        if [row['page'] for row in native]!=list(range(1,total+1)):
            return {'state':'needs_native'}
        decisions=selected_pages(db,digest,policy,1,total)
        if any(number not in decisions or decisions[number]['state']=='unresolved' and decisions[number]['reason']!='independent_ocr_not_verified'
               or number in existing and decisions[number]['stage']!='layout' for number in range(1,total+1)):
            return {'state':'waiting'}
        existing={n:{'accepted':decisions[n]['state']=='accepted'} for n in existing}
    if any(not 1 <= number <= total or result.get('accepted') is not True for number, result in existing.items()):
        return {'state': 'rejected'}
    missing = [page for page in range(1, total + 1) if page not in existing]
    if not missing:
        return None
    first = missing[0]
    count = 2 if first + 1 in missing else 1
    return {'stage': 'layout', 'first': first, 'count': count, 'total_pages': total}


def _finish_qualification(repo, job, context):
    from .ingestion_linked_act_grant import retain_linked_act
    with transaction(repo) as db:
        accepted = retain_linked_act(db, repo, job, context)
        preview = job['payload']['linked_act']
        reason = 'linked_act_verified' if accepted else 'linked_act_verification_incomplete'
        db.execute('UPDATE ingestion_container_links SET state=?,reason=? WHERE scan_id=? AND ordinal=?',
                   ('owned' if accepted else 'unresolved', reason, preview['scan_id'], preview['ordinal']))
        db.execute("UPDATE worker_jobs SET state='succeeded',last_error=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                   (None if accepted else reason, int(time.time()), job['id']))
    return Acknowledged(reason)


def _return_to_native(repo, job, context):
    with transaction(repo) as db:
        _require_preview(db,job,context)
        payload={**job['payload'],'linked_act':{**job['payload']['linked_act'],'phase':'native'}}
        db.execute("""UPDATE worker_jobs SET kind='ingestion_inspection_cpu',payload=?,state='queued',
            attempts=attempts-1,lease_token=NULL,lease_until=NULL,last_error='native_evidence_missing' WHERE id=?""",
            (encode(payload),job['id']))
    return Acknowledged('linked_act_awaiting_native')
