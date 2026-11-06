"""Inspect linked-act PDF pages in small, supervised CPU-only layout turns."""
import json
import sys
import time

from .document_quality import POLICY_VERSION
from .ingestion_admission_pool import admit_turn, abandon_unlaunched_turn, finish_turn, ready_subject, wait_subject
from .ingestion_controlled_process import run_controlled_process
from .ingestion_discovery import reserve_inspection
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
    context = record_context(repo, job)
    preview = job['payload']['linked_act']
    if preview.get('phase') != 'layout':
        raise RouteChanged('Linked act layout stage changed')
    document = preview['document']
    path = archived_pdf_path(document)
    with transaction(repo) as db:
        _require_preview(db, job, context)
        plan = _next_layout(db, document['sha256'])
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
        budget = reserve_inspection(repo, job, context['record_key'], context['record_revision'], {'active_seconds': turn['seconds']})
        if not budget['allowed']:
            disposition = 'finished'
            return _finish_preview(repo, job, context, budget['reason'])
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


def _next_layout(db, digest):
    metadata = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                          (digest, POLICY_VERSION)).fetchone()
    if metadata is None or not 1 <= metadata['total_pages'] <= 8:
        raise ValueError('Linked act requires a verified bounded physical page count')
    total = metadata['total_pages']
    rows = db.execute("""SELECT page,validation FROM document_page_versions WHERE digest=? AND policy_version=?
        AND stage='layout' ORDER BY page""", (digest, POLICY_VERSION)).fetchall()
    existing = {row['page']: json.loads(row['validation']) for row in rows}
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
