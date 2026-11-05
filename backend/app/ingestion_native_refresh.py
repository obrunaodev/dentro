"""Revisit bounded current institutional native failures after interpretation inputs change."""
import json
import re
import time

from collectors.archive import ArchiveEvidenceUnavailable, read_public_archive
from collectors.sources import LIMIT
from .ingestion_authority import qualified_definition
from .ingestion_lead_proof import expected_issuer, native_preview_pages
from .ingestion_native_policy import native_identity_input
from .ingestion_opening_header import NATIVE_IDENTITY_POLICY
from .ingestion_record_context import evidence_context, require_record_context
from .ingestion_registry import reader_status
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import encode, identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease


def dispatch_native_requalifications(repo, limit=100):
    """Repair current route-authorized failures independently of account search selections."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid native requalification limit')
    jobs = []
    for candidate in _candidates(repo, limit):
        payload = json.loads(candidate['payload'])
        if not isinstance(payload, dict) or payload.get('lead_stage') != 'pdf':
            continue
        if not _native_payload(payload):
            _gap(repo, candidate, 'native_preview_retained_input_invalid')
            continue
        try:
            context, issuer = _metadata_context(repo, candidate)
            token = native_identity_input(context, payload, issuer)
            if payload.get('native_identity_policy') == NATIVE_IDENTITY_POLICY and payload.get('native_identity_input') == token:
                continue
            if payload['reader_revision'] != context['reader_revision'] or payload['definition_hash'] != identity(context['definition']):
                _gap(repo, candidate, 'native_preview_reader_context_changed')
                continue
            context = evidence_context(repo, candidate['source_id'], candidate['record_key'], candidate['revision'])
            if not _retained_proof_valid(repo, context, payload):
                _gap(repo, candidate, 'native_preview_retained_input_invalid')
                continue
            job = _claim(repo, candidate, context, token)
            if job is not None:
                jobs.append(job)
        except ArchiveEvidenceUnavailable:
            _gap(repo, candidate, 'native_preview_archive_unavailable', availability='missing')
        except RouteChanged:
            _gap(repo, candidate, 'native_preview_context_changed')
    return jobs


def _candidates(repo, limit):
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('native_identity','[\"\",\"\"]',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        after = json.loads(db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='native_identity'" + suffix).fetchone()[0])
        query = '''SELECT record.source_id,record.record_key,record.revision,evidence.payload FROM discovery_records record
            JOIN ingestion_inspection_evidence evidence ON evidence.source_id=record.source_id
            AND evidence.record_key=record.record_key AND evidence.record_revision=record.revision AND evidence.state='incomplete'
            JOIN ingestion_routes route ON route.id='source:' || record.source_id AND route.mode='v2'
            WHERE (record.source_id>? OR record.source_id=? AND record.record_key>?)
            ORDER BY record.source_id,record.record_key LIMIT ?'''
        rows = db.execute(query, (after[0], after[0], after[1], limit)).fetchall()
        if not rows and after != ['', '']:
            rows = db.execute(query, ('', '', '', limit)).fetchall()
        following = [rows[-1]['source_id'], rows[-1]['record_key']] if rows else ['', '']
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='native_identity'",
            (json.dumps(following), int(time.time())))
        return rows


def _native_payload(payload):
    required = {'url', 'sha256', 'archive_key', 'selector', 'encoding_evidence', 'reader_revision', 'definition_hash'}
    if (not required <= payload.keys() or not isinstance(payload.get('lead_pdf'), dict)
            or not isinstance(payload['selector'], dict) or not isinstance(payload['encoding_evidence'], dict)
            or 'native_requalification' in payload and not _repair_marker_valid(payload['native_requalification'])):
        return False
    lead = payload['lead_pdf']
    document = lead.get('document')
    if not isinstance(lead.get('link'), dict) or not isinstance(document, dict):
        return False
    if any(not isinstance(owner.get(key), str) or not owner[key] for owner, fields in
           ((payload, ('url', 'sha256', 'archive_key', 'definition_hash')),
            (document, ('url', 'sha256', 'archive_key', 'media_type'))) for key in fields):
        return False
    native = lead.get('native')
    return (type(payload['reader_revision']) is int and payload['reader_revision'] > 0
            and ('native' not in lead or isinstance(native, dict) and isinstance(native.get('turn_id'), str) and 1 <= len(native['turn_id']) <= 240
                 and isinstance(native.get('output'), str) and len(native['output']) <= 250000))


def _repair_marker_valid(marker):
    if not isinstance(marker, dict):
        return False
    for name, minimum in (('archive_episode', 0), ('dependency_episode', 0), ('policy', 1)):
        if name in marker and (type(marker[name]) is not int or not minimum <= marker[name] <= 2 ** 63 - 1):
            return False
    for name in ('input', 'dispatch_input', 'head_input'):
        if name in marker and (not isinstance(marker[name], str) or re.fullmatch('[0-9a-f]{64}', marker[name]) is None):
            return False
    if 'job_key' in marker and (not isinstance(marker['job_key'], str) or len(marker['job_key']) > 240
            or marker['job_key'] != 'native-policy:' + marker.get('dispatch_input', '')):
        return False
    for name, allowed in (('mode', ('cached', 'archive')), ('state', ('queued', 'gap', 'complete')),
                          ('availability', ('missing', 'available'))):
        if name in marker and (not isinstance(marker[name], str) or marker[name] not in allowed):
            return False
    return 'reason' not in marker or isinstance(marker['reason'], str) and 1 <= len(marker['reason']) <= 240


def _retained_proof_valid(repo, context, payload):
    # This boundary parses retained external HTML/PDF/child receipts. Runtime
    # computation and claim transactions remain outside the validation catch.
    try:
        validate_native_archives(context, payload)
        if 'native' in payload['lead_pdf']:
            with repo.connection() as db:
                native_preview_pages(db, payload['lead_pdf'], context)
    except ArchiveEvidenceUnavailable:
        raise
    except ValueError:
        return False
    return True


def _metadata_context(repo, candidate):
    with repo.connection() as db:
        reader = reader_status(db, candidate['source_id'])
        if reader['state'] != 'enumeration_ready' or reader['channel_id'] is None:
            raise RouteChanged('Native preview reader is not ready')
        channel = db.execute('SELECT payload FROM ingestion_channels WHERE id=?', (reader['channel_id'],)).fetchone()
        registry = json.loads(channel['payload'])['registry_source_id']
        publisher = json.loads(db.execute('SELECT payload FROM registry_sources WHERE id=?', (registry,)).fetchone()[0])
        if publisher['kind'] != 'institution':
            raise RouteChanged('Native requalification requires an institutional publisher')
        context = {'source_id': candidate['source_id'], 'record_key': candidate['record_key'],
            'record_revision': candidate['revision'], 'reader_revision': reader['reader_revision'],
            'publisher': publisher, 'definition': qualified_definition(publisher)}
        return context, expected_issuer(db, publisher)


def validate_native_archives(context, payload):
    """Replay the exact owned-row candidate and archived PDF without performing another request."""
    from .ingestion_lead_links import opening_pdf_link
    from .ingestion_lead_inspection import _lead_scope
    from .ingestion_pdf import archived_pdf_path
    _, body = read_public_archive(payload['archive_key'], payload['sha256'], LIMIT)
    selected = opening_pdf_link(body, payload['url'], payload['selector'], payload['encoding_evidence'], _lead_scope(context, payload))
    if selected.get('state') != 'pending' or selected['link'] != payload['lead_pdf']['link']:
        raise RouteChanged('Native requalification opening row changed')
    archived_pdf_path(payload['lead_pdf']['document'])


def _claim(repo, candidate, context, token):
    with transaction(repo) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + candidate['source_id']], 'v2')
        require_record_context(db, context)
        row = _locked_evidence(db, candidate)
        if row is None or row['payload'] != candidate['payload']:
            return None
        payload = json.loads(row['payload'])
        previous = payload.get('native_requalification', {})
        episode = previous.get('archive_episode', 0) + (1 if previous.get('availability') == 'missing' else 0)
        head = _current_head_input(db, context)
        active = db.execute('SELECT state,last_error FROM worker_jobs WHERE job_key=?', (previous['job_key'],)).fetchone() if previous.get('job_key') else None
        dependency = previous.get('dependency_episode', 0) + int(_restored_dependency(active, previous, head))
        dispatch = {'input': token, 'fence': fence, 'archive_episode': episode}
        # Preserve pre-upgrade keys for the zero-episode case; changing their
        # shape would accidentally create new attempts for an unchanged dead job.
        if dependency:
            dispatch['dependency_episode'] = dependency
        dispatch_input = identity(dispatch)
        if previous.get('dispatch_input') == dispatch_input or active is not None and active['state'] in ('queued', 'running'):
            return None
        key = 'native-policy:' + dispatch_input
        prior = db.execute('SELECT state FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
        if prior is not None:
            return None
        mode = 'cached' if 'native' in payload['lead_pdf'] else 'archive'
        request = {'policy': NATIVE_IDENTITY_POLICY, 'input': token, 'dispatch_input': dispatch_input,
            'mode': mode, 'state': 'queued', 'job_key': key, 'archive_episode': episode, 'availability': 'available',
            'head_input': head, 'dependency_episode': dependency}
        job_payload = {'source_id': candidate['source_id'], 'record_key': candidate['record_key'],
            'record_revision': candidate['revision'], 'native_requalification': request, '_ingestion_fence': fence,
            'inspection_purpose': 'container'}
        job = JobQueue(repo).enqueue('ingestion_inspection_cpu', key, job_payload, transaction=db)
        if job is None:
            return None
        db.execute('UPDATE ingestion_inspection_evidence SET payload=?,updated_at=? WHERE source_id=? AND record_key=? AND record_revision=?',
            (encode({**payload, 'native_requalification': request}), int(time.time()), candidate['source_id'], candidate['record_key'], candidate['revision']))
        db.execute("UPDATE discovery_records SET outcome=CASE WHEN workspace_id IS NULL THEN 'needs_inspection' ELSE outcome END WHERE source_id=? AND record_key=? AND revision=?",
            (candidate['source_id'], candidate['record_key'], candidate['revision']))
        return job


def _current_head_input(db, context):
    from .ingestion_hierarchy_context import hierarchy_references
    generations = {}
    # The shared proof contract admits at most three parents plus the leaf;
    # require_record_context already locked and validated that complete set.
    for proof in hierarchy_references(context['record']):
        url = proof.get('requested_url', proof['url'])
        row = db.execute('SELECT generation FROM ingestion_hierarchy_pages WHERE source_id=? AND page_url=?',
            (context['source_id'], url)).fetchone()
        if row is None:
            raise RouteChanged('Native preview dependency head is unavailable')
        generations[url] = row['generation']
    return identity(generations)


def _restored_dependency(job, previous, head):
    # Queue cancellations are also used for explicit user drops. Only the exact
    # current-head rejection reasons can establish a dependency recovery episode.
    reasons = ('Institutional menu leaf is absent or changed in the current root',
               'Institutional section is absent or changed in the current root',
               'Institutional hierarchy parent page changed')
    return (job is not None and job['state'] == 'cancelled' and job['last_error'] in reasons
            and previous.get('head_input') != head)


def _locked_evidence(db, candidate):
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    return db.execute("SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=? AND record_revision=? AND state='incomplete'" + suffix,
        (candidate['source_id'], candidate['record_key'], candidate['revision'])).fetchone()


def _gap(repo, candidate, reason, availability=None):
    with transaction(repo) as db:
        try:
            capture_routes(db, ['shared-resources', 'source:' + candidate['source_id']], 'v2')
        except RouteChanged:
            return
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        current = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?' + suffix,
            (candidate['source_id'], candidate['record_key'])).fetchone()
        if current is None or current['revision'] != candidate['revision']:
            return
        row = _locked_evidence(db, candidate)
        if row is None or row['payload'] != candidate['payload']:
            return
        payload = json.loads(row['payload'])
        previous = payload.get('native_requalification')
        diagnostic = {**(previous if isinstance(previous, dict) else {}), 'state': 'gap', 'reason': reason}
        if availability is not None:
            diagnostic['availability'] = availability
        updated = {**payload, 'reason': reason, 'native_requalification': diagnostic}
        if updated != payload:
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?,updated_at=? WHERE source_id=? AND record_key=? AND record_revision=?',
                (encode(updated), int(time.time()), candidate['source_id'], candidate['record_key'], candidate['revision']))


def finish_unavailable_requalification(repo, job):
    """Record archive disappearance without treating a failed authority replay as accepted proof."""
    from .ingestion_inspection import _acknowledge
    candidate = job['payload']
    with transaction(repo) as db:
        guard_routes(db, job['kind'], candidate)
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        row = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?' + suffix,
            (candidate['source_id'], candidate['record_key'])).fetchone()
        if row is None or row['revision'] != candidate['record_revision']:
            raise RouteChanged('Unavailable preview record changed')
        row = _locked_evidence(db, {**candidate, 'revision': candidate['record_revision']})
        if row is None:
            raise RouteChanged('Unavailable preview evidence changed')
        payload = json.loads(row['payload'])
        if payload.get('native_requalification') != candidate['native_requalification']:
            raise RouteChanged('Unavailable preview request changed')
        verify_lease(db, job)
        diagnostic = {**payload['native_requalification'], 'state': 'gap',
            'reason': 'native_preview_archive_unavailable', 'availability': 'missing'}
        db.execute('UPDATE ingestion_inspection_evidence SET payload=?,updated_at=? WHERE source_id=? AND record_key=? AND record_revision=?',
            (encode({**payload, 'reason': diagnostic['reason'], 'native_requalification': diagnostic}), int(time.time()),
             candidate['source_id'], candidate['record_key'], candidate['record_revision']))
        _acknowledge(db, job, diagnostic['reason'])
    return Acknowledged('inspection_incomplete')
