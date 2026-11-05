"""Preview one positively linked opening PDF before giving it owned concurso processing rights."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time

from collectors.archive import read_public_archive
from collectors.deadline_fetch import fetch
from collectors.html_encoding import encoding_evidence
from collectors.protocols import permitted_listing
from collectors.public_session import request_public
from collectors.sources import LIMIT, PDF_LIMIT, archive_response
from .ingestion_admission_pool import abandon_unlaunched_turn, admit_turn, finish_turn, ready_subject, wait_subject
from .ingestion_controlled_process import run_controlled_process
from .ingestion_discovery import reserve_inspection
from .ingestion_downloads import _archive_download
from .ingestion_http_control import reserve_publisher
from .ingestion_lead_links import opening_pdf_link
from .ingestion_lead_proof import POLICY, PROOF_KIND, expected_issuer, matching_row_header, native_preview_pages
from .ingestion_opening_header import opening_preview_identity
from .ingestion_pdf import archived_pdf_path
from .ingestion_record_context import require_record_context
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import encode, identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease


def inspect_lead_candidate(repo, job, context):
    """Fetch only the candidate HTML or one replay-qualified opening PDF, retaining unowned previews."""
    from .ingestion_inspection import _finish
    if (context['publisher']['kind'] != 'institution' or context['definition']['role'] != 'institution'
            or not permitted_listing(context['definition'], context['record']['url'])):
        return _finish(repo, job, context, 'lead_requires_scoped_institution_page')
    previous = _current_payload(repo, context)
    if previous is not None and previous.get('lead_stage') == 'pdf_pending':
        return _fetch_pdf(repo, job, context, previous)
    url = context['record']['url']
    reserve_publisher(url)
    budget = reserve_inspection(repo, job, context['record_key'], context['record_revision'], {'page_fetches': 1, 'depth': 1})
    if not budget['allowed']:
        return _finish(repo, job, context, budget['reason'])
    body = request_public(context['definition'], url, fetcher=fetch,
                          permission={'roots': [], 'exact': [url]}, limit=LIMIT, timeout=20)
    selector = {key: value for key, value in context['definition']['config'].get('document', {}).items()
                if key in ('html_tag', 'html_class')}
    if not selector or not isinstance(body, bytes) or not 1 <= len(body) <= LIMIT:
        return _finish(repo, job, context, 'lead_container_content_unavailable')
    digest = hashlib.sha256(body).hexdigest()
    payload = {'url': url, 'sha256': digest, 'archive_key': archive_response('lead_containers', body, digest),
        'selector': selector, 'reader_revision': context['reader_revision'], 'definition_hash': identity(context['definition']),
        'encoding_evidence': encoding_evidence(body), 'lead_stage': 'html'}
    return _checkpoint(repo, job, context, previous, payload, 'ingestion_inspection_cpu', 'awaiting_inspection_cpu')


def _fetch_pdf(repo, job, context, previous):
    from .ingestion_inspection import _finish
    _, body = read_public_archive(previous['archive_key'], previous['sha256'], LIMIT)
    selected = opening_pdf_link(body, previous['url'], previous['selector'], previous['encoding_evidence'])
    if selected.get('state') != 'pending' or selected['link'] != previous['lead_pdf']['link']:
        return _finish(repo, job, context, 'lead_opening_row_requires_revalidation')
    if not _preview_storage_available(repo, job):
        return Acknowledged('waiting_storage')
    url = selected['link']['url']
    reserve_publisher(url)
    budget = reserve_inspection(repo, job, context['record_key'], context['record_revision'], {'file_previews': 1, 'depth': 2})
    if not budget['allowed']:
        return _finish(repo, job, context, budget['reason'])
    pdf = request_public(context['definition'], url, fetcher=fetch,
                         permission={'roots': [], 'exact': [url]}, limit=PDF_LIMIT, timeout=20)
    document = _archive_download(pdf, url)
    if document['media_type'] != 'application/pdf':
        return _finish(repo, job, context, 'lead_opening_response_not_pdf')
    payload = {**previous, 'lead_stage': 'pdf', 'lead_pdf': {**previous['lead_pdf'],
               'stage': 'fetched', 'document': document}}
    return _checkpoint(repo, job, context, previous, payload, 'ingestion_inspection_cpu', 'awaiting_inspection_cpu')


def _preview_storage_available(repo, job):
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive')))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    reserve = int(os.environ.get('DENTRO_DOWNLOAD_RESERVE_BYTES', str(2 * 1024 ** 3)))
    if reserve < 0:
        raise ValueError('Invalid download disk reserve')
    if shutil.disk_usage(root).free >= reserve + PDF_LIMIT:
        return True
    JobQueue(repo).defer(job, 'archive_disk_reserve', 60)
    return False


def inspect_lead_candidate_cpu(repo, job, context):
    """Run one HTML or two-page native preview in the existing fair 30-second inspection turn."""
    from .ingestion_inspection import _finish
    payload = _current_payload(repo, context)
    if payload is None or payload.get('lead_stage') not in ('html', 'pdf'):
        raise RouteChanged('Opening inspection has no current fetched input')
    phase = payload['lead_stage']
    if phase == 'html':
        path, _ = read_public_archive(payload['archive_key'], payload['sha256'], LIMIT)
        command = [sys.executable, '-m', 'app.ingestion_lead_links', str(path), payload['url'],
                   json.dumps(payload['selector']), json.dumps(payload['encoding_evidence'])]
        pinned = {'sha256': payload['sha256'], 'phase': phase}
    else:
        path = archived_pdf_path(payload['lead_pdf']['document'])
        command = [sys.executable, '-m', 'app.ingestion_pdf', path, '1', '2']
        pinned = {'sha256': payload['lead_pdf']['document']['sha256'], 'first': 1, 'count': 2, 'phase': phase}
    subject_payload = {'source_id': context['source_id'], 'record_key': context['record_key'],
                       'revision': context['record_revision'], 'reader_revision': context['reader_revision'],
                       'definition_hash': identity(context['definition']), 'phase': phase, 'sha256': pinned['sha256']}
    subject = ready_subject(repo, 'inspection', identity(subject_payload), subject_payload, context['source_id'], wake_dependency=True)
    try:
        turn = admit_turn(repo, job, subject, 'inspection', pinned)
    except Exception:
        wait_subject(repo, subject, subject_payload, 'lead_requires_revalidation')
        raise
    if not turn['admitted']:
        return Acknowledged('deferred')
    receipt, disposition = None, 'waiting'
    try:
        budget = reserve_inspection(repo, job, context['record_key'], context['record_revision'], {'active_seconds': 30})
        if not budget['allowed']:
            disposition = 'finished'
            return _finish(repo, job, context, budget['reason'])
        output = run_controlled_process(repo, job, turn, command)
        receipt = output['receipt']
        if not output['complete'] or receipt['reason'] != 'finished':
            disposition = 'finished'
            return _finish(repo, job, context, 'lead_preview_content_unreadable')
        result = _retain_html(repo, job, context, payload, output) if phase == 'html' else _retain_pdf(repo, job, context, payload, output, turn)
        disposition = 'finished'
        return result
    finally:
        if receipt is not None:
            finish_turn(repo, turn, disposition, None if disposition == 'finished' else 'lead_requires_revalidation')
        else:
            abandon_unlaunched_turn(repo, job, turn, disposition, 'lead_requires_revalidation')


def _retain_html(repo, job, context, previous, output):
    from .ingestion_inspection import _finish
    result = json.loads(output['output'])
    _, body = read_public_archive(previous['archive_key'], previous['sha256'], LIMIT)
    selected = opening_pdf_link(body, previous['url'], previous['selector'], previous['encoding_evidence'])
    if result['opening'] != selected or selected.get('state') != 'pending':
        return _finish(repo, job, context, selected.get('reason', 'unique_opening_pdf_link_unconfirmed'))
    payload = {**previous, 'html_content': result['content'], 'lead_stage': 'pdf_pending',
        'lead_pdf': {'proof_kind': PROOF_KIND, 'policy': POLICY, 'stage': 'pending', 'link': selected['link']}}
    return _checkpoint(repo, job, context, previous, payload, 'ingestion_inspection', 'awaiting_lead_pdf')


def _retain_pdf(repo, job, context, previous, output, turn):
    from .ingestion_inspection import _finish
    lead = {**previous['lead_pdf'], 'native': {'turn_id': turn['id'], 'output': output['output']}}
    with transaction(repo) as db:
        _require_current(db, job, context, previous)
        issuer = expected_issuer(db, context['publisher'])
        pages = native_preview_pages(db, lead, context)
    if issuer is None:
        return _finish(repo, job, context, 'lead_current_institution_identity_missing')
    parsed = opening_preview_identity(pages, issuer)
    if parsed['state'] != 'verified':
        return _finish(repo, job, context, parsed['reason'])
    if not matching_row_header(lead['link'], parsed):
        return _finish(repo, job, context, 'lead_official_row_header_conflict')
    if parsed['published_on'] is not None and lead['link']['published_on'] not in (None, parsed['published_on']):
        return _finish(repo, job, context, 'lead_publication_date_conflict')
    payload = {**previous, 'lead_stage': 'verified', 'text': '\n'.join(page['text'] for page in pages),
        'headings': previous['html_content']['headings'], 'links': previous['html_content']['links'],
        'lead_pdf': {**lead, 'stage': 'verified', 'identity': parsed}}
    return _checkpoint(repo, job, context, previous, payload, 'ingestion_admission', 'inspection_verified', state='verified')


def _current_payload(repo, context):
    with transaction(repo) as db:
        require_record_context(db, context)
        row = db.execute('SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=? AND record_revision=?',
                         (context['source_id'], context['record_key'], context['record_revision'])).fetchone()
    if row is None:
        return None
    payload = json.loads(row['payload'])
    if payload['reader_revision'] != context['reader_revision'] or payload['definition_hash'] != identity(context['definition']):
        raise RouteChanged('Opening inspection reader or definition changed')
    return payload


def _require_current(db, job, context, previous):
    guard_routes(db, job['kind'], job['payload'])
    require_record_context(db, context)
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    row = db.execute('SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=? AND record_revision=?' + suffix,
                     (context['source_id'], context['record_key'], context['record_revision'])).fetchone()
    if (None if row is None else json.loads(row['payload'])) != previous:
        raise RouteChanged('Opening HTML or PDF preview changed before commit')
    verify_lease(db, job)


def _checkpoint(repo, job, context, previous, payload, kind, outcome, state='fetched'):
    from .ingestion_inspection import _requeue
    with transaction(repo) as db:
        _require_current(db, job, context, previous)
        db.execute('''INSERT INTO ingestion_inspection_evidence VALUES (?,?,?,?,?,?)
            ON CONFLICT(source_id,record_key,record_revision) DO UPDATE SET state=excluded.state,payload=excluded.payload,updated_at=excluded.updated_at''',
            (context['source_id'], context['record_key'], context['record_revision'], state, encode(payload), int(time.time())))
        _requeue(db, job, kind)
    return Acknowledged(outcome)
