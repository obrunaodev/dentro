"""Inspect one uncertain official record without expanding a generic document root."""
import hashlib
import json
import re
import sys
import time
from urllib.error import URLError

from collectors.archive import ArchiveEvidenceUnavailable, read_public_archive
from collectors.html_encoding import ArchivedHtmlBody, encoding_evidence, validate_encoding_evidence
from collectors.banks import normalized
from collectors.protocols import permitted_listing
from collectors.public_session import request_public
from collectors.sources import LIMIT, archive_response
from collectors.deadline_fetch import fetch
from .ingestion_admission_pool import abandon_unlaunched_turn, admit_turn, finish_turn, ready_subject, wait_subject
from .ingestion_controlled_process import run_controlled_process
from .ingestion_discovery import remaining_inspection_seconds, reserve_inspection
from .ingestion_record_context import record_context, require_record_context
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import encode, identity, transaction
from .ingestion_http_control import reserve_publisher
from .job_queue import Acknowledged, verify_lease


def inspect_candidate(repo, job):
    """Fetch the literal candidate page only when an official scoped body is configured."""
    try:
        return _inspect_candidate(repo, job)
    except RouteChanged as error:
        return _continue_or_raise(repo, job, error)


def _inspect_candidate(repo, job):
    context = record_context(repo, job)
    if 'linked_act' in job['payload']:
        from .ingestion_linked_act_preview import fetch_linked_act_preview
        return fetch_linked_act_preview(repo, job)
    if context['definition']['config'].get('record_reader', {}).get('mode') in ('institution_hierarchy', 'institution_sections', 'institution_menu'):
        from .ingestion_lead_inspection import inspect_lead_candidate
        return inspect_lead_candidate(repo, job, context)
    record, definition = context['record'], context['definition']
    requalification = job['payload'].get('encoding_requalification')
    cached = (definition['config'].get('record_reader', {}).get('self_link') is True
              and record['url'] == record.get('listing_evidence', {}).get('url'))
    selector = {key: value for key, value in definition['config'].get('document', {}).items()
                if key in ('html_tag', 'html_class')}
    if (context['publisher']['kind'] not in ('institution', 'organizer') or definition['role'] != context['publisher']['kind']
            or not selector or record.get('unit_locator') is not None
            or record['url'] == record.get('listing_evidence', {}).get('url') and not cached
            or not permitted_listing(definition, record['url'])):
        return _finish(repo, job, context, 'inspection_requires_scoped_institution_page')
    if cached:
        title_tag = definition['config']['record_reader']['fields']['title'].get('tag')
        if title_tag in ('h1', 'h2', 'h3'):
            selector['title_tag'] = title_tag
    if context['publisher']['kind'] == 'organizer':
        with transaction(repo) as db:
            from .ingestion_organizers import organizer_inspection_allowed
            allowed = organizer_inspection_allowed(db, context['publisher'], record)
        if not allowed:
            return _finish(repo, job, context, 'organizer_contest_relationship_unconfirmed')
    if not cached and requalification is None:
        reserve_publisher(record['url'])
    budget = reserve_inspection(repo, job, context['record_key'], context['record_revision'], {'depth': 1, **({} if cached or requalification is not None else {'page_fetches': 1})})
    if not budget['allowed']:
        return _finish(repo, job, context, budget['reason'])
    permission = {'roots': [], 'exact': [record['url']]}
    session = definition['config'].get('public_session')
    if session is not None and permitted_listing(definition, session['url']):
        permission['exact'].append(session['url'])
    try:
        digest, archive, decoding, transport = _inspection_bytes(context, permission, cached, requalification)
    except (OSError, URLError, ValueError) as error:
        if job['attempts'] >= job['max_attempts']:
            return _finish(repo, job, context, 'inspection_page_fetch_failed')
        raise error
    payload = {'url': record['url'], 'sha256': digest, 'archive_key': archive,
               'reader_revision': context['reader_revision'], 'definition_hash': identity(definition), 'selector': selector,
               'encoding_evidence': decoding, **transport}
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        _require_page_authority(db, context)
        db.execute('''INSERT INTO ingestion_inspection_evidence VALUES (?,?,?,'fetched',?,?)
            ON CONFLICT(source_id,record_key,record_revision) DO UPDATE SET state='fetched',
            payload=excluded.payload,updated_at=excluded.updated_at''',
            (context['source_id'], context['record_key'], context['record_revision'], encode(payload), int(time.time())))
        verify_lease(db, job)
        _requeue(db, job, 'ingestion_inspection_cpu')
    return Acknowledged('awaiting_inspection_cpu')


def _inspection_bytes(context, permission, cached, requalification=None):
    if requalification is not None:
        inspected = context.get('inspection')
        if (inspected is None or requalification != {'policy': 2, 'sha256': inspected['sha256'],
                                                    'archive_key': inspected['archive_key']}):
            raise RouteChanged('Archived inspection input changed before requalification')
        _, body = read_public_archive(inspected['archive_key'], inspected['sha256'], LIMIT)
        # Old archives without transport receipts can only use supported byte/meta evidence.
        from collectors.html_encoding import restore_html_body
        transport = {key: inspected[key] for key in ('http_evidence', 'browser_evidence') if key in inspected}
        body = restore_html_body(body, transport)
        return inspected['sha256'], inspected['archive_key'], encoding_evidence(body), transport
    if cached:
        receipt = context['record']['listing_evidence']
        _, body = read_public_archive(receipt['archive_key'], receipt['sha256'], LIMIT)
        if 'encoding_evidence' in receipt:
            body = ArchivedHtmlBody(body, receipt['encoding_evidence'])
        return receipt['sha256'], receipt['archive_key'], encoding_evidence(body), {key: receipt[key]
            for key in ('http_evidence', 'browser_evidence') if key in receipt}
    body = request_public(context['definition'], context['record']['url'], fetcher=fetch, permission=permission, limit=LIMIT, timeout=20)
    if not isinstance(body, bytes) or not 1 <= len(body) <= LIMIT:
        raise ValueError('Inspection response exceeds the HTML boundary')
    digest = hashlib.sha256(body).hexdigest()
    return digest, archive_response('inspection_pages', body, digest), encoding_evidence(body), {
        'http_evidence': dict(getattr(body, 'http_evidence', {})),
        'browser_evidence': dict(getattr(body, 'browser_evidence', {}))}


def inspect_candidate_cpu(repo, job):
    """Read one acquired page in a fair, finite CPU turn and retain its decision evidence."""
    if 'authorization_claim_backfill' in job.get('payload', {}):
        from .ingestion_claim_backfill import backfill_claims
        return backfill_claims(repo, job)
    try:
        return _inspect_candidate_cpu(repo, job)
    except ArchiveEvidenceUnavailable:
        if 'native_requalification' not in job['payload']:
            raise
        from .ingestion_native_refresh import finish_unavailable_requalification
        return finish_unavailable_requalification(repo, job)
    except RouteChanged as error:
        return _continue_or_raise(repo, job, error)


def _inspect_candidate_cpu(repo, job):
    if 'relationship_recovery' in job['payload']:
        from .ingestion_relationship_recovery import recover_relationships
        return recover_relationships(repo, job)
    context = record_context(repo, job)
    if 'linked_act' in job['payload']:
        from .ingestion_linked_act_preview import inspect_linked_act_cpu
        return inspect_linked_act_cpu(repo, job)
    if context['definition']['config'].get('record_reader', {}).get('mode') in ('institution_hierarchy', 'institution_sections', 'institution_menu'):
        from .ingestion_lead_inspection import inspect_lead_candidate_cpu
        return inspect_lead_candidate_cpu(repo, job, context)
    with transaction(repo) as db:
        _require_page_authority(db, context)
        row = db.execute('''SELECT state,payload FROM ingestion_inspection_evidence
            WHERE source_id=? AND record_key=? AND record_revision=?''',
            (context['source_id'], context['record_key'], context['record_revision'])).fetchone()
    if row is None or row['state'] != 'fetched':
        raise RouteChanged('Inspection input is no longer available')
    payload = json.loads(row['payload'])
    if payload['reader_revision'] != context['reader_revision'] or payload['definition_hash'] != identity(context['definition']):
        raise RouteChanged('Inspection reader changed')
    path, body = read_public_archive(payload['archive_key'], payload['sha256'], LIMIT)
    if 'encoding_evidence' not in payload:
        from collectors.html_encoding import restore_html_body
        updated = {**payload, 'encoding_evidence': encoding_evidence(restore_html_body(body, payload))}
        with transaction(repo) as db:
            guard_routes(db, job['kind'], job['payload'])
            _require_page_authority(db, context)
            current = db.execute('''SELECT state,payload FROM ingestion_inspection_evidence WHERE source_id=?
                AND record_key=? AND record_revision=?''',
                (context['source_id'], context['record_key'], context['record_revision'])).fetchone()
            if current is None or current['state'] != 'fetched' or json.loads(current['payload']) != payload:
                raise RouteChanged('Fetched inspection changed during decoding requalification')
            verify_lease(db, job)
            db.execute('''UPDATE ingestion_inspection_evidence SET payload=? WHERE source_id=?
                AND record_key=? AND record_revision=?''',
                (encode(updated), context['source_id'], context['record_key'], context['record_revision']))
        payload = updated
    decoding = validate_encoding_evidence(body, payload['encoding_evidence'])
    subject_payload = {'source_id': context['source_id'], 'record_key': context['record_key'], 'revision': context['record_revision'], 'encoding_evidence': decoding,
                       'requalification': job['payload'].get('encoding_requalification')}
    subject = ready_subject(repo, 'inspection', identity(subject_payload), subject_payload, context['source_id'], wake_dependency=True)
    try:
        remaining = remaining_inspection_seconds(repo, job, context['record_key'], context['record_revision'])
        turn = admit_turn(repo, job, subject, 'inspection', {'digest': payload['sha256'], 'selector': payload['selector'], 'encoding_evidence': decoding},
                          max_seconds=max(1, remaining))
    except Exception:
        wait_subject(repo, subject, subject_payload, 'inspection_requires_revalidation')
        raise
    if not turn['admitted']:
        return Acknowledged('deferred')
    receipt, disposition = None, 'waiting'
    try:
        budget = reserve_inspection(repo, job, context['record_key'], context['record_revision'], {'active_seconds': turn['seconds']})
        if not budget['allowed']:
            disposition = 'finished'
            return _finish(repo, job, context, budget['reason'])
        output = run_controlled_process(repo, job, turn, [sys.executable, '-m', 'app.ingestion_inspection_cpu',
            str(path), payload['url'], json.dumps(payload['selector']), json.dumps(decoding)])
        receipt = output['receipt']
        if not output['complete'] or receipt['reason'] != 'finished':
            disposition = 'finished'
            return _finish(repo, job, context, 'inspection_content_unreadable')
        result = json.loads(output['output'])
        if (not isinstance(result, dict) or not isinstance(result.get('text'), str) or len(result['text']) > 100000
                or not isinstance(result.get('headings'), list) or len(result['headings']) > 20
                or any(not isinstance(value, str) or len(value) > 2000 for value in result['headings'])):
            raise ValueError('Inspection returned invalid bounded content')
        if result.get('encoding_evidence') != decoding:
            raise ValueError('Inspection decoding evidence changed in the CPU result')
        links = result.get('links')
        if not isinstance(links, list) or len(links) > 512:
            raise ValueError('Inspection returned invalid bounded links')
        from .ingestion_container import link_relationship
        for link in links:
            link_relationship(link, None)
        disposition = 'finished'
        return _retain_result(repo, job, context, payload, result)
    finally:
        if receipt is not None:
            finish_turn(repo, turn, disposition, None if disposition == 'finished' else 'inspection_requires_revalidation')
        else:
            abandon_unlaunched_turn(repo, job, turn, disposition, None if disposition == 'finished' else 'inspection_requires_revalidation')


def _retain_result(repo, job, context, payload, result):
    text = normalized(result['text'])
    notices = set(re.findall(r'\bedital\s*(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b', text))
    headings = [normalized(value) for value in result['headings'] if re.search(r'\bconcursos? publicos?\b', normalized(value))]
    heading_notices = set(re.findall(r'\bedital\s*(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b', headings[0])) if len(headings) == 1 else set()
    confirmed = len(result['headings']) == 1 and len(notices) == 1 and notices == heading_notices
    payload = {**payload, 'text': result['text'], 'headings': result['headings'], 'links': result['links'],
               'reason': None if confirmed else 'inspection_identity_ambiguous'}
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        _require_page_authority(db, context)
        current = db.execute('''SELECT state,payload FROM ingestion_inspection_evidence
            WHERE source_id=? AND record_key=? AND record_revision=?''',
            (context['source_id'], context['record_key'], context['record_revision'])).fetchone()
        if current is None or current['state'] != 'fetched' or json.loads(current['payload']) != {key: value for key, value in payload.items() if key not in ('text', 'headings', 'links', 'reason')}:
            raise RouteChanged('Inspection page changed before its result committed')
        if context['publisher']['kind'] == 'institution':
            from .ingestion_authorization_quantity import CLAIM_POLICY, authorization_quantities
            payload['authorization_quantities'] = authorization_quantities(result['text'])
            payload['authorization_claim_policy'] = CLAIM_POLICY
            from .ingestion_authorization_claims import retain_authorization_claims
            retain_authorization_claims(db, context, payload)
        if not confirmed:
            from .ingestion_organizer_gazette import inspection_gazette_reference
            reference = inspection_gazette_reference(db, context, result['links'])
            if reference is not None:
                payload = {**payload, 'gazette_reference': reference, 'reason': None}
                confirmed = True
        db.execute('''UPDATE ingestion_inspection_evidence SET state=?,payload=?,updated_at=?
            WHERE source_id=? AND record_key=? AND record_revision=?''',
            ('verified' if confirmed else 'incomplete', encode(payload), int(time.time()),
             context['source_id'], context['record_key'], context['record_revision']))
        if not confirmed:
            db.execute("UPDATE discovery_records SET outcome=CASE WHEN workspace_id IS NULL THEN 'inspection_incomplete' ELSE outcome END WHERE source_id=? AND record_key=? AND revision=?",
                       (context['source_id'], context['record_key'], context['record_revision']))
        verify_lease(db, job)
        if confirmed:
            _requeue(db, job, 'ingestion_admission')
        else:
            _acknowledge(db, job, 'inspection_identity_ambiguous')
    return Acknowledged('inspection_verified' if confirmed else 'inspection_incomplete')


def _finish(repo, job, context, reason):
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        require_record_context(db, context)
        previous = db.execute('''SELECT payload FROM ingestion_inspection_evidence WHERE source_id=?
            AND record_key=? AND record_revision=?''',
            (context['source_id'], context['record_key'], context['record_revision'])).fetchone()
        evidence = {} if previous is None else json.loads(previous['payload'])
        db.execute("UPDATE discovery_records SET outcome=CASE WHEN workspace_id IS NULL THEN 'inspection_incomplete' ELSE outcome END WHERE source_id=? AND record_key=? AND revision=?",
                   (context['source_id'], context['record_key'], context['record_revision']))
        db.execute('''INSERT INTO ingestion_inspection_evidence VALUES (?,?,?,'incomplete',?,?)
            ON CONFLICT(source_id,record_key,record_revision) DO UPDATE SET state='incomplete',
            payload=excluded.payload,updated_at=excluded.updated_at''',
            (context['source_id'], context['record_key'], context['record_revision'], encode({**evidence, 'reason': reason}), int(time.time())))
        verify_lease(db, job)
        _acknowledge(db, job, reason)
    return Acknowledged('inspection_incomplete')


def _require_page_authority(db, context):
    from .ingestion_organizers import require_organizer_record
    require_record_context(db, context)
    require_organizer_record(db, context)


def _requeue(db, job, kind):
    db.execute('''UPDATE worker_jobs SET kind=?,state='queued',attempts=0,available_at=?,updated_at=?,
        lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?''', (kind, int(time.time()), int(time.time()), job['id']))


def _acknowledge(db, job, reason):
    db.execute('''UPDATE worker_jobs SET state='succeeded',available_at=?,updated_at=?,
        lease_token=NULL,lease_until=NULL,last_error=? WHERE id=?''', (int(time.time()), int(time.time()), reason, job['id']))


def _continue_or_raise(repo, job, error):
    from .ingestion_candidate_jobs import continue_new_record
    if continue_new_record(repo, job):
        return Acknowledged('superseded')
    raise error
