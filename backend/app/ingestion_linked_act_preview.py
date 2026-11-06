"""Fetch a proven linked act as an unowned, bounded inspection candidate."""
import json
import time

from collectors.public_session import request_public
from collectors.sources import PDF_LIMIT
from collectors.deadline_fetch import fetch
from collectors.transport import transport_url
from .ingestion_discovery import reserve_inspection
from .ingestion_downloads import _archive_download
from .ingestion_http_control import reserve_publisher
from .ingestion_linked_act_relationship import recorded_homologation
from .ingestion_record_context import record_context, require_record_context
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import canonical_workspace, encode, identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease


def request_linked_act_preview(db, repo, context, workspace, scan, ordinal, link, fence):
    """Schedule a single exact observed attachment without granting ownership."""
    notice = workspace.get('notice_id')
    if not isinstance(notice, str):
        return None
    proof = recorded_homologation(context, notice, link)
    if proof is None:
        return None
    key = 'linked-act:' + identity({'workspace': workspace['id'], 'scan': scan, 'ordinal': ordinal, 'fence': fence, 'proof': proof})
    if db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?', (key,)).fetchone() is not None:
        return key
    payload = {'source_id': context['source_id'], 'record_key': context['record_key'],
        'record_revision': context['record_revision'], 'inspection_purpose': 'container', '_ingestion_fence': fence,
        'linked_act': {'workspace_id': workspace['id'], 'scan_id': scan, 'ordinal': ordinal,
                       'notice_id': notice, 'proof': proof, 'phase': 'fetch'}}
    JobQueue(repo).enqueue('ingestion_inspection', key, payload, transaction=db)
    return key


def _require_preview(db, job, context):
    guard_routes(db, job['kind'], job['payload'])
    require_record_context(db, context)
    preview = job['payload']['linked_act']
    if context.get('inspection') is None:
        raise RouteChanged('Linked act source inspection is no longer verified')
    scan = db.execute('SELECT * FROM ingestion_container_scans WHERE id=?', (preview['scan_id'],)).fetchone()
    link = db.execute('SELECT * FROM ingestion_container_links WHERE scan_id=? AND ordinal=?',
                      (preview['scan_id'], preview['ordinal'])).fetchone()
    from .ingestion_storage import lock_admission_pool, locked_row
    from .ingestion_container_reuse import container_signature
    lock_admission_pool(db)
    workspace = canonical_workspace(db, preview['workspace_id'])
    if (scan is None or link is None or workspace != preview['workspace_id'] or scan['workspace_id'] != workspace
            or scan['source_id'] != context['source_id'] or scan['record_key'] != context['record_key']
            or scan['record_revision'] != context['record_revision'] or scan['digest'] != context['inspection']['sha256']
            or link['state'] != 'unresolved' or json.loads(link['payload']) != preview['proof']['link']):
        raise RouteChanged('Linked act no longer matches the current source page')
    row = locked_row(db, 'contest_workspaces', 'id', workspace)
    marker = db.execute('SELECT fingerprint FROM ingestion_container_contexts WHERE scan_id=?', (scan['id'],)).fetchone()
    workspace_payload = json.loads(row['payload'])
    if marker is None:
        raise RouteChanged('Linked act container scope changed')
    if marker['fingerprint'] != container_signature(context, workspace_payload):
        from .ingestion_work_policy import document_work_scope
        original = preview.get('original_scope')
        if (not isinstance(original, dict) or set(original) != {'status', 'catalog_decision'}
                or document_work_scope(db, workspace_payload, preview['document']['url'], preview['unit_key']) != 'legal_update'
                or marker['fingerprint'] != container_signature(context, {**workspace_payload, **original})):
            raise RouteChanged('Linked act container scope changed')
    if 'raw_revision' in preview:
        resource = db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?',
                              (preview['resource_key'],)).fetchone()
        if resource is None or resource['raw_revision'] != preview['raw_revision']:
            raise RouteChanged('Linked act was replaced by a newer PDF revision')
    if row is None or json.loads(row['payload']).get('notice_id') != preview['notice_id']:
        raise RouteChanged('Linked act edition changed')
    if recorded_homologation(context, preview['notice_id'], preview['proof']['link']) != preview['proof']:
        raise RouteChanged('Linked act relationship no longer matches its archived page')
    verify_lease(db, job)


def fetch_linked_act_preview(repo, job):
    """Fetch exactly the linked PDF and retain it as unowned preview evidence."""
    context = record_context(repo, job)
    with transaction(repo) as db:
        _require_preview(db, job, context)
    preview = job['payload']['linked_act']
    if preview['phase'] != 'fetch':
        raise RouteChanged('Linked act fetch stage changed')
    from .ingestion_lead_inspection import _preview_storage_available
    if not _preview_storage_available(repo, job):
        return Acknowledged('waiting_storage')
    budget = reserve_inspection(repo, job, context['record_key'], context['record_revision'], {'file_previews': 1, 'depth': 2})
    if not budget['allowed']:
        return _finish_preview(repo, job, context, budget['reason'])
    url = transport_url(preview['proof']['url'])
    reserve_publisher(url)
    exact = [url]
    session = context['definition']['config'].get('public_session')
    if session is not None:
        from collectors.protocols import permitted_listing
        if permitted_listing(context['definition'], session['url']):
            exact.append(session['url'])
    body = request_public(context['definition'], url, fetcher=fetch, permission={'roots': [], 'exact': exact},
                          limit=PDF_LIMIT, timeout=20)
    document = _archive_download(body, url)
    if document['media_type'] != 'application/pdf':
        return _finish_preview(repo, job, context, 'linked_act_response_not_pdf')
    with transaction(repo) as db:
        _require_preview(db, job, context)
        payload = {**job['payload'], 'linked_act': {**preview, 'phase': 'native', 'document': document}}
        db.execute('''UPDATE worker_jobs SET kind='ingestion_inspection_cpu',payload=?,state='queued',attempts=0,
            available_at=?,updated_at=?,lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?''',
            (encode(payload), int(time.time()), int(time.time()), job['id']))
    return Acknowledged('linked_act_fetched')


def _finish_preview(repo, job, context, reason):
    with transaction(repo) as db:
        _require_preview(db, job, context)
        db.execute('UPDATE ingestion_container_links SET reason=? WHERE scan_id=? AND ordinal=?',
                   (reason, job['payload']['linked_act']['scan_id'], job['payload']['linked_act']['ordinal']))
        db.execute("UPDATE worker_jobs SET state='succeeded',last_error=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                   (reason, int(time.time()), job['id']))
    return Acknowledged('linked_act_incomplete')


def inspect_linked_act_cpu(repo, job):
    """Read at most eight native pages without treating rejected text as evidence."""
    import sys
    from .ingestion_admission_pool import admit_turn, abandon_unlaunched_turn, finish_turn, ready_subject, wait_subject
    from .ingestion_controlled_process import run_controlled_process
    from .ingestion_page_plan import retain_page_batch
    from .ingestion_pdf import _page_result, archived_pdf_path
    from .ingestion_page_packets import decode_page_packets

    context = record_context(repo, job)
    preview = job['payload']['linked_act']
    if preview.get('phase') != 'native':
        raise RouteChanged('Linked act preview stage changed')
    with transaction(repo) as db:
        _require_preview(db, job, context)
    document = preview['document']
    path = archived_pdf_path(document)
    subject_payload = {'source_id': context['source_id'], 'record_key': context['record_key'],
        'revision': context['record_revision'], 'linked_act': identity(preview['proof']), 'sha256': document['sha256']}
    subject = ready_subject(repo, 'inspection', identity(subject_payload), subject_payload, context['source_id'], wake_dependency=True)
    try:
        turn = admit_turn(repo, job, subject, 'inspection', {'sha256': document['sha256'], 'first': 1, 'count': 8}, max_seconds=5)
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
        output = run_controlled_process(repo, job, turn, [sys.executable, '-m', 'app.ingestion_pdf', path, '1', '8'])
        receipt = output['receipt']
        if not output['complete'] or receipt['reason'] != 'finished':
            disposition = 'finished'
            return _finish_preview(repo, job, context, 'linked_act_native_unreadable')
        result = _page_result(decode_page_packets(output['output'], True), False)
        if result['next_page'] is not None or len(result['pages']) != result['total_pages']:
            disposition = 'finished'
            return _finish_preview(repo, job, context, 'linked_act_exceeds_preview_page_limit')
        with transaction(repo) as db:
            _require_preview(db, job, context)
            retain_page_batch(db, document['sha256'], 'native', result)
        disposition = 'waiting'
        return _handoff_layout(repo, job, context)
    finally:
        if receipt is not None:
            finish_turn(repo, turn, disposition, None if disposition == 'finished' else 'linked_act_requires_revalidation')
        else:
            abandon_unlaunched_turn(repo, job, turn, disposition, 'linked_act_requires_revalidation')


def _handoff_layout(repo, job, context):
    with transaction(repo) as db:
        _require_preview(db, job, context)
        preview = {**job['payload']['linked_act'], 'phase': 'layout'}
        db.execute("""UPDATE worker_jobs SET kind='ingestion_layout',payload=?,state='queued',attempts=0,
            available_at=?,updated_at=?,lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?""",
            (encode({**job['payload'], 'linked_act': preview}), int(time.time()), int(time.time()), job['id']))
    return Acknowledged('linked_act_awaiting_layout')


def request_changed_linked_act_preview(db, repo, context, grant, proof, document, revision):
    """Queue one bounded reinspection of a newly fetched immutable PDF revision."""
    linked = proof['evidence']['linked_act']
    relation = linked['relation']
    if recorded_homologation(context, relation['notice_id'], relation['link']) != relation:
        return None
    key = 'linked-act-revision:' + identity({'grant': grant['id'], 'revision': revision,
                                              'sha256': document['sha256'], 'fence': context['fence']})
    if db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?', (key,)).fetchone() is not None:
        return key
    payload = {'source_id': context['source_id'], 'record_key': context['record_key'],
        'record_revision': context['record_revision'], 'inspection_purpose': 'container', '_ingestion_fence': context['fence'],
        'linked_act': {'workspace_id': grant['workspace_id'], 'scan_id': linked['scan_id'], 'ordinal': linked['ordinal'],
                       'notice_id': relation['notice_id'], 'proof': relation, 'phase': 'native', 'document': document,
                       'original_scope': linked['original_scope'], 'unit_key': grant['unit_key'],
                       'resource_key': grant['resource_key'], 'raw_revision': revision}}
    JobQueue(repo).enqueue('ingestion_inspection_cpu', key, payload, transaction=db)
    return key


def wake_changed_linked_acts(db, repo, context, workspace, scan, fence):
    """Retry a changed PDF once its original source evidence becomes available again."""
    linked_scan = repo._json_field(db, 'payload', 'evidence', 'linked_act', 'scan_id')
    pending = db.execute("SELECT 1 FROM ingestion_resource_grants WHERE workspace_id=? AND source_id=? AND record_key=? "
        "AND method='isolated_act' AND active=0 AND " + linked_scan + '=? LIMIT 1',
        (workspace['id'], context['source_id'], context['record_key'], scan)).fetchone()
    if pending is None:
        return
    cursor_key = 'linked-wake:' + scan
    db.execute("INSERT INTO ingestion_repair_cursors VALUES (?, '', 0) ON CONFLICT DO NOTHING", (cursor_key,))
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    cursor = db.execute('SELECT cursor FROM ingestion_repair_cursors WHERE kind=?' + suffix, (cursor_key,)).fetchone()[0]
    query = """SELECT * FROM ingestion_resource_grants WHERE workspace_id=? AND source_id=?
        AND record_key=? AND method='isolated_act' AND active=0 AND id>? AND """ + linked_scan + '=? ORDER BY id LIMIT 16'
    args = (workspace['id'], context['source_id'], context['record_key'])
    rows = db.execute(query, (*args, cursor, scan)).fetchall()
    if not rows and cursor:
        rows = db.execute(query, (*args, '', scan)).fetchall()
    db.execute('UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind=?',
               (rows[-1]['id'] if rows else '', int(time.time()), cursor_key))
    for grant in rows:
        proof = json.loads(grant['payload'])
        linked = proof['evidence'].get('linked_act')
        if not isinstance(linked, dict) or linked.get('scan_id') != scan:
            continue
        link = db.execute('SELECT state,reason FROM ingestion_container_links WHERE scan_id=? AND ordinal=?',
                          (scan, linked['ordinal'])).fetchone()
        if (link is None or link['state'] != 'unresolved' or not isinstance(link['reason'], str) or not (link['reason'].startswith('linked_act_')
                                                                  or link['reason'] == 'inspection_budget_exhausted')):
            continue
        version = db.execute("""SELECT state.raw_revision,version.payload FROM ingestion_resource_state state
            JOIN resource_versions version ON version.resource_key=state.resource_key AND version.revision=state.raw_revision
            WHERE state.resource_key=?""", (grant['resource_key'],)).fetchone()
        if version is None or version['raw_revision'] == proof['evidence']['unit_locator']['raw_revision']:
            continue
        request_changed_linked_act_preview(db, repo, {**context, 'fence': fence}, grant, proof,
                                           json.loads(version['payload']), version['raw_revision'])
