"""Acquire finite banca readers from verified institutional concurso links without a model."""
import hashlib
import json
import time
from collections import Counter
from urllib.parse import parse_qs, urlsplit

from collectors.deadline_fetch import fetch
from collectors.protocols import parse_html
from collectors.listing_records import ListingTree, elements
from collectors.registry import validate_source
from collectors.sources import LIMIT, archive_response
from .ingestion_container import edition_relationship
from .ingestion_organizer_authority import approve_organizer_endpoint
from .ingestion_organizers import _current_link
from .ingestion_routes import capture_routes, guard_routes, RouteChanged
from .ingestion_storage import encode, identifier, identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease
from .source_registry import SourceRegistry

ACQUISITION_POLICY = 4


def dispatch_organizer_acquisitions(repo, sources, limit=100):
    """Recover missing acquisitions for selected publishers without reviving unchanged exhausted jobs."""
    if not isinstance(sources, (set, list, tuple)) or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid organizer acquisition scope')
    sources = sorted({identifier(source) for source in sources})
    jobs, remaining = [], limit
    for offset in range(0, len(sources), 500):
        batch = sources[offset:offset + 500]
        with transaction(repo) as db:
            db.execute("INSERT INTO ingestion_repair_cursors VALUES ('organizer_acquisition','',0) ON CONFLICT DO NOTHING")
            suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
            cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='organizer_acquisition'" + suffix).fetchone()[0]
            query = 'SELECT id FROM ingestion_organizer_links WHERE id>? AND source_id IN (' + ','.join('?' for _ in batch) + ') ORDER BY id LIMIT ?'
            rows = db.execute(query, (cursor, *batch, remaining)).fetchall()
            if not rows and cursor:
                rows = db.execute(query, ('', *batch, remaining)).fetchall()
            db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='organizer_acquisition'",
                       (rows[-1]['id'] if rows else '', int(time.time())))
        for row in rows:
            try:
                with transaction(repo) as db:
                    job = request_organizer_acquisition(db, repo, row['id'])
                    if job is not None:
                        jobs.append(job)
            except RouteChanged:
                continue
        remaining -= len(rows)
        if remaining == 0:
            break
    return jobs


def request_organizer_acquisition(db, repo, link_id):
    """Coalesce one reader acquisition for each current institutional link revision."""
    identifier(link_id)
    row = db.execute('SELECT * FROM ingestion_organizer_links WHERE id=?', (link_id,)).fetchone()
    if row is None:
        raise ValueError('Unknown institutional organizer link')
    if _current_link(db, row) is None:
        return None
    fingerprint = identity({'revision': row['record_revision'], 'proof': json.loads(row['payload']), 'policy': ACQUISITION_POLICY})
    fence = capture_routes(db, ['shared-resources', 'source:' + row['source_id']], 'v2')
    payload = {'source_id': row['source_id'], 'link_id': link_id, 'link_fingerprint': fingerprint,
        '_ingestion_fence': fence}
    key = 'organizer_acquire:' + identity({'link': link_id, 'fingerprint': fingerprint, 'owner': fence})
    previous = db.execute('SELECT state FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
    if previous is not None and previous['state'] != 'cancelled':
        return None
    return JobQueue(repo).enqueue('ingestion_organizer_acquire', key,
                                 payload, transaction=db)


def acquire_organizer_reader(repo, job):
    """Validate one exact public page and retain authority and technical readiness separately."""
    link, parent = _snapshot(repo, job)
    candidate = _register_endpoint(repo, job, link, parent)
    if candidate is None:
        return _finish(repo, job, 'organizer_rejection_preserved')
    if candidate.get('definition') is not None:
        from .ingestion_authority import qualified_definition
        qualified_definition(candidate)
        return _finish(repo, job, 'organizer_existing_reader_preserved')
    body = fetch(link['url'], permission={'roots': [], 'exact': [link['url']]}, timeout=20, limit=LIMIT)
    if not isinstance(body, bytes) or not 1 <= len(body) <= LIMIT:
        raise ValueError('Organizer reader sample exceeds its HTML boundary')
    receipt = {'url': link['url'], 'sha256': hashlib.sha256(body).hexdigest()}
    for name in ('http_evidence', 'browser_evidence'):
        evidence = getattr(body, name, None)
        if evidence is not None:
            if not isinstance(evidence, dict):
                raise ValueError('Invalid organizer sample transport evidence')
            receipt[name] = evidence
    receipt['archive_key'] = archive_response('organizer_reader_samples', body, receipt['sha256'])
    definition, reason = _reader(candidate, link, body)
    browser = receipt.get('browser_evidence', {})
    denied = browser.get('denied_dependencies', {})
    if (definition is None and isinstance(denied, dict) and isinstance(denied.get('items'), list)
            and any(isinstance(item, dict) and item.get('reason') == 'permission_denied' for item in denied['items'])):
        reason = 'organizer_render_dependency_denied'
        from .ingestion_organizer_event_discovery import discover_event_reader
        try:
            discovered = discover_event_reader(candidate, body, fetch)
        except ValueError:
            discovered = None
        if discovered is not None:
            definition, event_receipt = discovered
            receipt['event_capture'] = event_receipt
            reason = 'organizer_exact_event_verified'
    return _commit_reader(repo, job, candidate, definition, reason, receipt)


def _register_endpoint(repo, job, link, parent):
    registry = SourceRegistry(repo)
    entry = {'id': 'organizer_' + identity({'url': link['url'], 'scope': parent['geography'], 'branch': parent['branch']}),
        'label': ('Banca · ' + parent['label'])[:160], 'url': link['url'], 'provenance_url': json.loads(link['payload'])['inspection']['url'],
        'kind': 'organizer', 'jurisdiction': parent['jurisdiction'], 'branch': parent['branch'], 'geography': parent['geography'], 'definition': None}
    entry['reader_template'] = _definition(entry, 'main')
    with transaction(repo) as db:
        _require_link(db, job)
        row = db.execute('''SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=?
            AND record_revision=?''', (link['source_id'], link['record_key'], link['record_revision'])).fetchone()
        inspected = json.loads(row['payload'])
        entry['discovery_evidence'] = {'method': 'archived_institution_concurso_link', 'organizer_link_id': link['id'],
            'official_link': {key: inspected[key] for key in ('url', 'archive_key', 'sha256')}}
        inserted = registry.discover(entry, lease=job, transaction=db)
        if inserted:
            # Do not race the first acquisition with generic registry validation.
            db.execute('UPDATE source_validation_tasks SET next_check_at=? WHERE source_id=?', (int(time.time()) + 86400, entry['id']))
    candidate_id = registry.identity_for(entry)
    if candidate_id is None:
        raise RouteChanged('Organizer registry identity changed before acquisition')
    candidate = registry.get(candidate_id)
    if not approve_organizer_endpoint(repo, candidate, link, job):
        return None
    return registry.get(candidate_id)


def _commit_reader(repo, job, candidate, definition, reason, receipt):
    with transaction(repo) as db:
        _require_link(db, job)
        candidate['reader_template'] = definition if definition is not None else _definition(candidate, 'main')
        candidate['protocol_validation'] = {'status': 'sample_validated' if definition is not None else 'blocked',
            'reason': reason, 'enumeration_verified': definition is not None, 'historical_coverage_verified': False,
            'checked_at': int(time.time()), 'samples': [], 'errors': [], 'pages': [receipt]}
        candidate['definition'] = definition
        SourceRegistry(repo).revise(candidate, candidate['revision'], 'protocol_sample_validation', int(time.time()) + 86400, lease=job, transaction=db)
        db.execute('UPDATE source_validation_tasks SET next_check_at=? WHERE source_id=?', (int(time.time()) + 86400, candidate['id']))
        _acknowledge(db, job)
    return Acknowledged('organizer_reader_ready' if definition is not None else 'organizer_reader_blocked')


def _snapshot(repo, job):
    from .ingestion_authority import require_authority
    if not isinstance(job, dict) or job.get('kind') != 'ingestion_organizer_acquire' or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid organizer reader acquisition job')
    with transaction(repo) as db:
        row = _require_link(db, job)
        parent = require_authority(db, json.loads(row['payload'])['registry_id'])
    return dict(row), parent


def _require_link(db, job):
    guard_routes(db, job['kind'], job['payload'])
    verify_lease(db, job)
    row = db.execute('SELECT * FROM ingestion_organizer_links WHERE id=?', (identifier(job['payload'].get('link_id')),)).fetchone()
    if (row is None or row['source_id'] != job['payload']['source_id']
            or identity({'revision': row['record_revision'], 'proof': json.loads(row['payload']), 'policy': ACQUISITION_POLICY}) != job['payload'].get('link_fingerprint')
            or _current_link(db, row) is None):
        raise RouteChanged('Institutional organizer link was revoked or superseded')
    return row


def _definition(entry, tag, heading='h1', scoped_class=None):
    url = urlsplit(entry['url'])
    query = parse_qs(url.query, keep_blank_values=True)
    if any(len(values) != 1 for values in query.values()):
        raise ValueError('Organizer endpoint has an ambiguous query namespace')
    config = {'listing_tag': tag, 'document': {'html_tag': tag}, 'record_reader': {
        'self_link': True, 'record': {'tag': tag}, 'kind': 'contest_candidate', 'fields': {'title': {'tag': heading}}}}
    if scoped_class is not None:
        config['listing_class'] = scoped_class
        config['document']['html_class'] = scoped_class
        config['record_reader']['record']['class'] = scoped_class
    if query:
        config['namespace_query'] = {key: values[0] for key, values in query.items()}
    return validate_source({'url': entry['url'], 'label': entry['label'], 'adapter': 'html', 'role': 'organizer',
        'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'geography': entry['geography'],
        'allowed_hosts': [url.hostname], 'path_prefix': url.path or '/', 'config': config})


def _reader(entry, link, body):
    try:
        candidates = _reader_boundaries(body, link['notice_id'])
    except (ValueError, UnicodeError):
        return None, 'exact_concurso_page_structure_or_identity_unconfirmed'
    for tag, heading, scoped_class in candidates:
        definition = _definition(entry, tag, heading, scoped_class)
        try:
            records, metadata = parse_html(body, definition, entry['url'])
        except (ValueError, UnicodeError):
            continue
        if (len(records) == 1 and metadata.get('exhaustion') == 'explicit_end'
                and edition_relationship({'headings': [], 'title': records[0]['title']}, link['notice_id'])[0] == 'owned'):
            return definition, 'exact_concurso_page_verified'
    return None, 'exact_concurso_page_structure_or_identity_unconfirmed'


def _heading_text(node):
    return ' '.join(' '.join(child if isinstance(child, str) else _heading_text(child)
                             for child in node.children).split())


def _reader_boundaries(body, notice):
    tree = ListingTree()
    tree.feed(body.decode('utf-8', errors='replace'))
    nodes = list(elements(tree.root))
    # Inspection also sees hidden/template scopes, so visible-only uniqueness would leak their links.
    pending, all_nodes = [tree.root], []
    while pending:
        node = pending.pop()
        all_nodes.append(node)
        pending.extend(child for child in node.children if not isinstance(child, str))
    tags = Counter(node.tag for node in all_nodes)
    classes = Counter((node.tag, value) for node in all_nodes for value in set(node.attrs.get('class', '').split()))
    candidates = []
    for node in nodes:
        if node.tag not in ('main', 'article', 'section', 'div'):
            continue
        headings = [child for child in elements(node) if child.tag in ('h1', 'h2', 'h3')]
        titles = [_heading_text(heading) for heading in headings]
        if edition_relationship({'title': '', 'headings': titles}, notice)[0] != 'owned':
            continue
        matching = [heading for heading in headings
                    if edition_relationship({'title': _heading_text(heading), 'headings': []}, notice)[0] == 'owned']
        if len(matching) != 1:
            continue
        if node.tag != 'div' and tags[node.tag] == 1:
            candidates.append((node.tag, matching[0].tag, None))
        # A visible unique class scopes both listing metadata and later document inspection.
        for value in node.attrs.get('class', '').split():
            if 1 <= len(value) <= 160 and classes[node.tag, value] == 1:
                candidates.append((node.tag, matching[0].tag, value))
        if len(candidates) > 32:
            raise ValueError('Organizer content boundary candidates exceed the finite acquisition budget')
    return candidates


def _finish(repo, job, outcome):
    with transaction(repo) as db:
        _require_link(db, job)
        _acknowledge(db, job)
    return Acknowledged(outcome)


def _acknowledge(db, job):
    verify_lease(db, job)
    db.execute("UPDATE worker_jobs SET state='succeeded',last_error=NULL,lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?", (int(time.time()), job['id']))
