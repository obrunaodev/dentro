"""Preview one positively linked opening PDF before giving it owned concurso processing rights."""
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import time

from collectors.archive import ArchiveEvidenceUnavailable, read_public_archive
from collectors.deadline_fetch import fetch
from collectors.html_encoding import encoding_evidence
from collectors.protocols import permitted_listing
from collectors.public_session import request_public
from collectors.sources import LIMIT, PDF_LIMIT, archive_response
from .ingestion_admission_pool import abandon_unlaunched_turn, admit_turn, finish_turn, ready_subject, wait_subject
from .ingestion_controlled_process import controlled_receipt_directory, run_controlled_process
from .ingestion_discovery import reserve_inspection
from .ingestion_downloads import _archive_download
from .ingestion_http_control import reserve_publisher
from .ingestion_lead_links import opening_pdf_link, section_lead_scope
from .ingestion_lead_proof import POLICY, PROOF_KIND, expected_issuer, matching_row_header, native_preview_pages
from .ingestion_opening_header import NATIVE_IDENTITY_POLICY, opening_preview_identity
from .ingestion_pdf import archived_pdf_path
from .ingestion_record_context import require_record_context
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import encode, identifier, identity, transaction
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
    section = section_lead_scope(context)
    if section is not None:
        return _stage_section_html(repo, job, context, previous, section)
    url = context['record']['url']
    reserve_publisher(url)
    budget = reserve_inspection(repo, job, context['record_key'], context['record_revision'], {'page_fetches': 1, 'depth': 1})
    if not budget['allowed']:
        return _finish(repo, job, context, budget['reason'])
    body = request_public(context['definition'], url, fetcher=fetch,
                          permission={'roots': [], 'exact': [url]}, limit=LIMIT, timeout=20)
    selector = {key: value for key, value in context['definition']['config'].get('document', {}).items()
                if key in ('html_tag', 'html_class')}
    if context['definition']['config'].get('record_reader', {}).get('mode') == 'institution_menu':
        from .ingestion_menu_detail import qualify_menu_detail
        selector = qualify_menu_detail(body, url, context['record']['title'], encoding_evidence(body))
        if selector is None:
            return _finish(repo, job, context, 'menu_detail_scope_or_opening_row_unconfirmed')
    if not selector or not isinstance(body, bytes) or not 1 <= len(body) <= LIMIT:
        return _finish(repo, job, context, 'lead_container_content_unavailable')
    digest = hashlib.sha256(body).hexdigest()
    payload = {'url': url, 'sha256': digest, 'archive_key': archive_response('lead_containers', body, digest),
        'selector': selector, 'reader_revision': context['reader_revision'], 'definition_hash': identity(context['definition']),
        'encoding_evidence': encoding_evidence(body), 'lead_stage': 'html'}
    return _checkpoint(repo, job, context, previous, payload, 'ingestion_inspection_cpu', 'awaiting_inspection_cpu')



def _stage_section_html(repo, job, context, previous, section):
    receipt = section['record']['listing_evidence']
    _, body = read_public_archive(receipt['archive_key'], receipt['sha256'], LIMIT)
    from collectors.html_encoding import ArchivedHtmlBody
    decoding = encoding_evidence(ArchivedHtmlBody(body, receipt['encoding_evidence']))
    payload = {'url': receipt['url'], 'sha256': receipt['sha256'], 'archive_key': receipt['archive_key'],
        'selector': {}, 'reader_revision': context['reader_revision'], 'definition_hash': identity(context['definition']),
        'encoding_evidence': decoding, 'section_proof': section['proof'], 'lead_stage': 'html'}
    return _checkpoint(repo, job, context, previous, payload, 'ingestion_inspection_cpu', 'awaiting_inspection_cpu')


def _lead_scope(context, payload):
    section = section_lead_scope(context)
    if section is None:
        if 'section_proof' in payload:
            raise RouteChanged('Section inspection requires its qualified section reader')
        return None
    if payload.get('section_proof') != section['proof']:
        raise RouteChanged('Section inspection no longer matches its original scoped record')
    return section


def _fetch_pdf(repo, job, context, previous):
    from .ingestion_inspection import _finish
    _, body = read_public_archive(previous['archive_key'], previous['sha256'], LIMIT)
    selected = opening_pdf_link(body, previous['url'], previous['selector'], previous['encoding_evidence'], _lead_scope(context, previous))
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
    if job['payload'].get('native_requalification') is not None:
        result = _requalification(repo, job, context, payload)
        if result is not None:
            return result
    phase = payload['lead_stage']
    if phase == 'html':
        path, _ = read_public_archive(payload['archive_key'], payload['sha256'], LIMIT)
        command = [sys.executable, '-m', 'app.ingestion_lead_links', str(path), payload['url'],
                   json.dumps(payload['selector']), json.dumps(payload['encoding_evidence'])]
        section = _lead_scope(context, payload)
        section_input = None if section is None else encode(section).encode()
        if section_input is not None and len(section_input) > 1024 * 1024:
            return _finish(repo, job, context, 'section_preview_context_limit')
        pinned = {'sha256': payload['sha256'], 'phase': phase}
        if section_input is not None:
            pinned['section_context_sha256'] = hashlib.sha256(section_input).hexdigest()
    else:
        path = archived_pdf_path(payload['lead_pdf']['document'])
        command = [sys.executable, '-m', 'app.ingestion_pdf', path, '1', '2']
        pinned = {'sha256': payload['lead_pdf']['document']['sha256'], 'first': 1, 'count': 2, 'phase': phase}
    subject_payload = {'source_id': context['source_id'], 'record_key': context['record_key'],
                       'revision': context['record_revision'], 'reader_revision': context['reader_revision'],
                       'definition_hash': identity(context['definition']), 'phase': phase, 'sha256': pinned['sha256']}
    subject_key = identity(subject_payload)
    if 'native_requalification' in job['payload']:
        subject_key = identity({'native_input': subject_key, 'repair': job['payload']['native_requalification']['dispatch_input']})
    subject = ready_subject(repo, 'inspection', subject_key, subject_payload, context['source_id'], wake_dependency=True)
    try:
        turn = admit_turn(repo, job, subject, 'inspection', pinned, max_seconds=10)
    except Exception:
        wait_subject(repo, subject, subject_payload, 'lead_requires_revalidation')
        raise
    if not turn['admitted']:
        return Acknowledged('deferred')
    receipt, disposition, section_path = None, 'waiting', None
    try:
        budget = reserve_inspection(repo, job, context['record_key'], context['record_revision'], {'active_seconds': turn['seconds']})
        if not budget['allowed']:
            disposition = 'finished'
            if job['payload'].get('native_requalification') is not None:
                return _retain_requalification_gap(repo, job, context, payload, budget['reason'])
            return _finish(repo, job, context, budget['reason'])
        if phase == 'html' and section_input is not None:
            section_path = _write_section_input(turn, section_input)
            command.extend(['--section-file', str(section_path), pinned['section_context_sha256']])
        output = run_controlled_process(repo, job, turn, command)
        receipt = output['receipt']
        if not output['complete'] or receipt['reason'] != 'finished':
            disposition = 'finished'
            return _finish(repo, job, context, 'lead_preview_content_unreadable')
        result = _retain_html(repo, job, context, payload, output) if phase == 'html' else _retain_pdf(repo, job, context, payload, output, turn)
        disposition = 'finished'
        return result
    finally:
        _finish_section_input(section_path, receipt)
        if receipt is not None:
            finish_turn(repo, turn, disposition, None if disposition == 'finished' else 'lead_requires_revalidation')
        else:
            abandon_unlaunched_turn(repo, job, turn, disposition, 'lead_requires_revalidation')



def _write_section_input(turn, body):
    folder = controlled_receipt_directory() / 'section-inputs'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    path = folder / (identifier(turn['id']) + '.json')
    # A live or unconfirmed child may still need this input; remove it only
    # after confirmed exit, retaining the digest and original archive references.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as handle:
        handle.write(body)
    return path



def _finish_section_input(path, receipt):
    if path is None or receipt is None or receipt.get('confirmed_exit') is not True:
        return
    try:
        path.unlink()
    except OSError as error:
        # The accepted worker result must not be retried merely because this
        # reconstructable private transport file could not be removed.
        logging.getLogger(__name__).warning('Completed section input cleanup failed: %s', type(error).__name__)


def _retain_html(repo, job, context, previous, output):
    from .ingestion_authorization_quantity import CLAIM_POLICY, authorization_quantities
    from .ingestion_lead_links import lead_projection, section_preview_content
    result = json.loads(output['output'])
    _, body = read_public_archive(previous['archive_key'], previous['sha256'], LIMIT)
    section = _lead_scope(context, previous)
    selected = opening_pdf_link(body, previous['url'], previous['selector'], previous['encoding_evidence'], section)
    projection = lead_projection(body, previous['url'], previous['selector'], previous['encoding_evidence'], section)
    text = section_preview_content(projection)['text'] if section is not None else projection['text']
    if result.get('content', {}).get('text') != text:
        raise ValueError('Lead inspection text differs from archived scoped content')
    quantities = authorization_quantities(text)
    if result['opening'] != selected or selected.get('state') != 'pending':
        return _finish_lead_html(repo, job, context, previous, quantities,
            selected.get('reason', 'unique_opening_pdf_link_unconfirmed'))
    payload = {**previous, 'html_content': result['content'], 'lead_stage': 'pdf_pending',
        'authorization_quantities': quantities, 'authorization_claim_policy': CLAIM_POLICY,
        'lead_pdf': {'proof_kind': PROOF_KIND, 'policy': POLICY, 'stage': 'pending', 'link': selected['link']}}
    return _checkpoint(repo, job, context, previous, payload, 'ingestion_inspection', 'awaiting_lead_pdf')


def _finish_lead_html(repo, job, context, previous, quantities, reason):
    from .ingestion_authorization_claims import retain_authorization_claims
    from .ingestion_authorization_quantity import CLAIM_POLICY
    from .ingestion_inspection import _acknowledge
    payload = {**previous, 'authorization_quantities': quantities, 'authorization_claim_policy': CLAIM_POLICY, 'reason': reason}
    with transaction(repo) as db:
        _require_current(db, job, context, previous)
        retain_authorization_claims(db, context, payload)
        db.execute("UPDATE discovery_records SET outcome=CASE WHEN workspace_id IS NULL THEN 'inspection_incomplete' ELSE outcome END WHERE source_id=? AND record_key=? AND revision=?",
                   (context['source_id'], context['record_key'], context['record_revision']))
        db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete',payload=?,updated_at=? WHERE source_id=? AND record_key=? AND record_revision=?",
                   (encode(payload), int(time.time()), context['source_id'], context['record_key'], context['record_revision']))
        _acknowledge(db, job, reason)
    return Acknowledged('inspection_incomplete')


def _retain_pdf(repo, job, context, previous, output, turn):
    lead = {**previous['lead_pdf'], 'native': {'turn_id': turn['id'], 'output': output['output']}}
    return _interpret_native(repo, job, context, previous, lead)


def _interpret_native(repo, job, context, previous, lead):
    from .ingestion_native_policy import native_identity_input
    with transaction(repo) as db:
        _require_current(db, job, context, previous)
        issuer = expected_issuer(db, context['publisher'])
        pages = native_preview_pages(db, lead, context)
    interpreted = {**previous, 'lead_pdf': lead}
    token = native_identity_input(context, interpreted, issuer)
    if issuer is None:
        return _retain_unconfirmed_native(repo, job, context, previous, lead, 'lead_current_institution_identity_missing', token)
    parsed = opening_preview_identity(pages, issuer)
    if parsed['state'] != 'verified':
        return _retain_unconfirmed_native(repo, job, context, previous, lead, parsed['reason'], token)
    if not matching_row_header(lead['link'], parsed):
        return _retain_unconfirmed_native(repo, job, context, previous, lead, 'lead_official_row_header_conflict', token)
    if parsed['published_on'] is not None and lead['link']['published_on'] not in (None, parsed['published_on']):
        return _retain_unconfirmed_native(repo, job, context, previous, lead, 'lead_publication_date_conflict', token)
    payload = {**_completed_requalification(previous), 'native_identity_policy': NATIVE_IDENTITY_POLICY, 'native_identity_input': token,
        'lead_stage': 'verified', 'text': '\n'.join(page['text'] for page in pages),
        'headings': previous['html_content']['headings'], 'links': previous['html_content']['links'],
        'lead_pdf': {**lead, 'stage': 'verified', 'identity': parsed}}
    return _checkpoint(repo, job, context, previous, payload, 'ingestion_admission', 'inspection_verified', state='verified')


def _retain_unconfirmed_native(repo, job, context, previous, lead, reason, token):
    from .ingestion_inspection import _acknowledge
    with transaction(repo) as db:
        # The accepted output belongs to this exact fetched input. Rechecking
        # and storing under one lock prevents a late failure from replacing a newer preview.
        _require_current(db, job, context, previous)
        _require_native_input(db, context, {**previous, 'lead_pdf': lead}, token)
        payload = {**_completed_requalification(previous), 'lead_pdf': lead, 'native_identity_policy': NATIVE_IDENTITY_POLICY,
            'native_identity_input': token, 'reason': reason}
        db.execute("UPDATE discovery_records SET outcome=CASE WHEN workspace_id IS NULL THEN 'inspection_incomplete' ELSE outcome END WHERE source_id=? AND record_key=? AND revision=?",
            (context['source_id'], context['record_key'], context['record_revision']))
        db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete',payload=?,updated_at=? WHERE source_id=? AND record_key=? AND record_revision=?",
            (encode(payload), int(time.time()), context['source_id'], context['record_key'], context['record_revision']))
        _acknowledge(db, job, reason)
    return Acknowledged('inspection_incomplete')


def _require_native_input(db, context, payload, token):
    from .ingestion_native_policy import native_identity_input
    from .ingestion_authority import require_authority
    publisher = require_authority(db, context['registry_id'])
    if hasattr(db, 'raw') and publisher.get('institution_id') is not None:
        # Legal organization names are independently editable; keep that issuer
        # stable through the final write, as the authority rows already are.
        db.execute('SELECT payload FROM ingestion_organizations WHERE id=? FOR SHARE', (publisher['institution_id'],)).fetchone()
    if native_identity_input({**context, 'publisher': publisher}, payload, expected_issuer(db, publisher)) != token:
        raise RouteChanged('Native interpretation issuer changed before commit')


def _completed_requalification(payload):
    updated = dict(payload)
    updated.pop('reason', None)
    if 'native_requalification' in updated:
        updated['native_requalification'] = {**updated['native_requalification'], 'state': 'complete'}
    return updated


def _requalification(repo, job, context, payload):
    from .ingestion_native_policy import native_identity_input
    from .ingestion_native_refresh import validate_native_archives
    request = job['payload']['native_requalification']
    with transaction(repo) as db:
        _require_current(db, job, context, payload)
        issuer = expected_issuer(db, context['publisher'])
        if (payload.get('native_requalification') != request
                or native_identity_input(context, payload, issuer) != request['input']):
            raise RouteChanged('Native requalification interpretation changed')
    try:
        validate_native_archives(context, payload)
    except ArchiveEvidenceUnavailable:
        return _retain_requalification_gap(repo, job, context, payload, 'native_preview_archive_unavailable', 'missing')
    if request['mode'] == 'cached':
        return _interpret_native(repo, job, context, payload, payload['lead_pdf'])
    if request['mode'] != 'archive':
        raise ValueError('Invalid native requalification mode')
    return None


def _retain_requalification_gap(repo, job, context, previous, reason, availability=None):
    from .ingestion_inspection import _acknowledge
    with transaction(repo) as db:
        _require_current(db, job, context, previous)
        diagnostic = {**previous['native_requalification'], 'state': 'gap', 'reason': reason}
        if availability is not None:
            diagnostic['availability'] = availability
        payload = {**previous, 'native_requalification': diagnostic, 'reason': reason}
        db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete',payload=?,updated_at=? WHERE source_id=? AND record_key=? AND record_revision=?",
            (encode(payload), int(time.time()), context['source_id'], context['record_key'], context['record_revision']))
        _acknowledge(db, job, reason)
    return Acknowledged('inspection_incomplete')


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
    _lead_scope(context, payload)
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
        if 'native_identity_input' in payload:
            _require_native_input(db, context, payload, payload['native_identity_input'])
        if 'authorization_quantities' in payload:
            from .ingestion_authorization_claims import retain_authorization_claims
            retain_authorization_claims(db, context, payload)
        db.execute('''INSERT INTO ingestion_inspection_evidence VALUES (?,?,?,?,?,?)
            ON CONFLICT(source_id,record_key,record_revision) DO UPDATE SET state=excluded.state,payload=excluded.payload,updated_at=excluded.updated_at''',
            (context['source_id'], context['record_key'], context['record_revision'], state, encode(payload), int(time.time())))
        _requeue(db, job, kind)
    return Acknowledged(outcome)
