"""Retain literal competition-site leads from a verified, isolated gazette article."""
import json
import re
import time
from urllib.parse import urlsplit

from collectors.archive import read_public_archive
from collectors.authority import source_host
from collectors.banks import normalized, public_url
from .ingestion_html import current_html_projection
from .ingestion_permissions import _current_grant
from .ingestion_storage import encode, identity
from .job_queue import JobQueue
from .source_registry import SourceRegistry


def request_literal_issuer_leads(db, repo, context, employer):
    """Queue unverified site leads without granting publisher authority or inventing an address."""
    record = context['record']
    if record.get('record_type') != 'publication':
        return []
    grant = db.execute('''SELECT * FROM ingestion_resource_grants WHERE source_id=? AND record_key=?
        AND record_revision=? AND active=1 AND method='container' ORDER BY id LIMIT 1''',
        (context['source_id'], record['record_key'], context['record_revision'])).fetchone()
    if grant is None or not _current_grant(db, grant, {'ownership': 'container'}):
        return []
    proof = json.loads(grant['payload'])
    if proof['evidence'].get('gazette_publication') is not True:
        return []
    row = db.execute('''SELECT s.payload,v.digest,v.archive_key FROM ingestion_resource_state r
        JOIN resource_semantics s ON s.resource_key=r.resource_key AND s.generation=r.semantic_generation
        JOIN resource_versions v ON v.resource_key=r.resource_key AND v.revision=r.raw_revision
        WHERE r.resource_key=?''', (grant['resource_key'],)).fetchone()
    if row is None:
        return []
    projection = json.loads(row['payload'])
    if not current_html_projection(projection):
        return []
    read_public_archive(row['archive_key'], row['digest'], 10 * 1024 * 1024)
    from .ingestion_issuer_alias import act_issuer_aliases
    aliases = act_issuer_aliases(projection['text'], employer['name'])
    alias = aliases[0] if len(aliases) == 1 else None
    leads = _competition_addresses(projection['text'])
    return [_queue_lead(db, repo, context, employer, row, grant['id'], url, passage, alias) for url, passage in leads]


def _competition_addresses(text):
    if not isinstance(text, str):
        raise ValueError('Invalid official article text')
    found = {}
    for line in text[:32000].splitlines():
        if len(line) > 4000:
            continue
        folded = normalized(line)
        if not re.search(r'\bconcurso\b', folded) or not re.search(r'\b(?:endereco|portal|pagina|site)\b', folded):
            continue
        urls = re.findall(r'https://[^\s<>"\']{1,1000}', line)
        if len(urls) != 1:
            continue
        url = urls[0].rstrip('.,;:)]}')
        if public_url(url) and source_host(url) is not None:
            document_path = urlsplit(url).path.lower().endswith(('.pdf', '.zip', '.doc', '.docx', '.xls', '.xlsx'))
            if not document_path:
                found[url] = line[:1000]
        if len(found) == 4:
            break
    return sorted(found.items())


def _queue_lead(db, repo, context, employer, archive, grant_id, url, passage, alias):
    from .notice_details import canonical_notice_id, notice_identifier
    scope = employer['scope']
    native = {'url': url, 'institution_id': employer['id'], 'jurisdiction': scope['jurisdiction'],
              'branch': scope['branch'], 'geography': scope['geography']}
    label = alias['displayed_name'] if alias is not None else employer['name']
    candidate = {'id': 'gazette_' + identity(native)[:40], 'url': url, 'label': label,
        'kind': 'institution', 'jurisdiction': scope['jurisdiction'], 'branch': scope['branch'],
        'geography': scope['geography'], 'status': 'discovered', 'collection_status': 'unvalidated',
        'provenance_url': context['record']['url'], 'definition': None, 'institution_id': employer['id'],
        'discovery_evidence': {'method': 'gazette_literal_competition_address', 'source_id': context['source_id'],
            'record_key': context['record']['record_key'], 'record_revision': context['record_revision'],
            'archive_key': archive['archive_key'], 'sha256': archive['digest'], 'passage': passage,
            'notice_id': canonical_notice_id(notice_identifier({'pages': [{'page': 1, 'text': context['record']['title']}]})),
            **({'issuer_alias': alias} if alias is not None else {})}}
    SourceRegistry(repo).discover(candidate, transaction=db)
    geo = scope['geography']
    role = repo._json_field(db, 'payload', 'kind')
    row = db.execute('''SELECT id,payload,authority_status,revision FROM registry_sources WHERE url=? AND jurisdiction=? AND branch=?
        AND state IS NOT DISTINCT FROM ? AND municipality_id IS NOT DISTINCT FROM ? AND ''' + role + "='institution' LIMIT 1",
        (url, scope['jurisdiction'], scope['branch'], geo['state'], geo['municipality_id'])).fetchone()
    if row is None:
        raise ValueError('Literal institution candidate was not retained')
    source = row['id']
    stored = json.loads(row['payload'])
    indexed = db.execute('SELECT organization_id FROM ingestion_employer_names WHERE registry_id=? AND active=1', (source,)).fetchone()
    if ((indexed is not None and indexed['organization_id'] != employer['id'])
            or (stored.get('institution_id') is not None and stored['institution_id'] != employer['id'])
            or (indexed is None and normalized(stored['label']) not in (normalized(employer['name']), normalized(label)))):
        return {'source_id': source, 'target_id': None, 'url': url, 'authority': 'conflicting_organization'}
    scope_proof = stored.get('authority_evidence', {})
    if row['authority_status'] == 'approved' and scope_proof.get('method') == 'archived_gazette_portal_edition':
        if scope_proof.get('match', {}).get('notice_id') != candidate['discovery_evidence']['notice_id']:
            return {'source_id': source, 'target_id': None, 'url': url, 'authority': 'different_edition_requires_separate_channel'}
        from .ingestion_authority import require_authority
        from .ingestion_routes import RouteChanged
        try:
            require_authority(db, source)
        except RouteChanged:
            return {'source_id': source, 'target_id': None, 'url': url, 'authority': 'approval_stale'}
        return {'source_id': source, 'target_id': 'institution:' + source, 'url': url, 'authority': 'approved'}
    previous_evidence = stored.get('discovery_evidence', {})
    if (row['authority_status'] == 'pending' and previous_evidence.get('method') == 'gazette_literal_competition_address'
            and (stored.get('label') != label or previous_evidence != candidate['discovery_evidence'])):
        stored.update(label=label, discovery_evidence=candidate['discovery_evidence'])
        SourceRegistry(repo).revise(stored, row['revision'], 'refresh_gazette_issuer_alias', transaction=db)
    target = 'institution:' + source
    payload = {'kind': 'institution', 'jurisdiction': scope['jurisdiction'], 'branch': scope['branch'],
               'state': geo['state'], 'municipality_id': geo['municipality_id'], 'label': label,
               'initial_urls': [url], 'registry_id': source,
               'gazette_lead': {'source_id': context['source_id'], 'record_key': context['record']['record_key'],
                   'record_revision': context['record_revision'], 'grant_id': grant_id,
                   'digest': archive['digest'], 'employer': employer['evidence']}}
    db.execute("INSERT INTO discovery_targets(id,payload,status) VALUES (?,?,'unresolved') ON CONFLICT(id) DO NOTHING",
               (target, encode(payload)))
    previous = db.execute('SELECT payload FROM discovery_targets WHERE id=?' +
                          (' FOR UPDATE' if hasattr(db, 'raw') else ''), (target,)).fetchone()
    if 'gazette_lead' in json.loads(previous['payload']):
        encoded = encode(payload)
        db.execute('UPDATE discovery_targets SET payload=? WHERE id=? AND payload<>?', (encoded, target, encoded))
    due = db.execute('SELECT next_check_at FROM discovery_targets WHERE id=?', (target,)).fetchone()['next_check_at']
    if due <= int(time.time()):
        JobQueue(repo).enqueue('institution_discovery', 'institution-discovery:' + target,
                               {'target_id': target}, priority=50, transaction=db)
    status = row['authority_status']
    if status == 'approved':
        from .ingestion_authority import require_authority
        from .ingestion_routes import RouteChanged
        try:
            require_authority(db, source)
        except RouteChanged:
            status = 'approval_stale'
    return {'source_id': source, 'target_id': target, 'url': url, 'authority': status}


def literal_lead_current(repo, target):
    """Recheck the act, issuer and immutable bytes before researching its candidate site."""
    if not isinstance(target, dict) or not isinstance(target.get('gazette_lead'), dict):
        raise ValueError('Invalid gazette site research target')
    from .ingestion_storage import transaction
    with transaction(repo) as db:
        return literal_lead_current_db(db, target)


def literal_lead_current_db(db, target, exclude_registry=None):
    """Revalidate a gazette lead within an existing authority transaction."""
    if not isinstance(target, dict) or not isinstance(target.get('gazette_lead'), dict):
        raise ValueError('Invalid gazette site research target')
    from .ingestion_authority import require_authority
    from .ingestion_employers import employer_evidence_current, resolve_employer
    from .ingestion_routes import RouteChanged, capture_routes
    proof = target['gazette_lead']
    try:
        capture_routes(db, ['shared-resources', 'source:' + proof['source_id']], 'v2')
        if not employer_evidence_current(db, {'institution_id': proof['employer']['organization_id'],
                                              'identity_evidence': {'employer': proof['employer']}}):
            return False
        grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE id=? AND active=1', (proof['grant_id'],)).fetchone()
        if (grant is None or grant['source_id'] != proof['source_id'] or grant['record_key'] != proof['record_key']
                or grant['record_revision'] != proof['record_revision']
                or not _current_grant(db, grant, {'ownership': 'container'})):
            return False
        evidence = json.loads(grant['payload'])
        if evidence['evidence'].get('gazette_publication') is not True:
            return False
        publication = db.execute('SELECT payload FROM discovery_records WHERE source_id=? AND record_key=?',
                                 (proof['source_id'], proof['record_key'])).fetchone()
        issuer = resolve_employer(db, require_authority(db, evidence['registry_id']), json.loads(publication['payload']),
                                  exclude_registry=exclude_registry)
        if issuer is None or issuer['id'] != proof['employer']['organization_id']:
            return False
        row = db.execute('''SELECT v.digest,v.archive_key,s.payload FROM ingestion_resource_state r
            JOIN resource_versions v ON v.resource_key=r.resource_key AND v.revision=r.raw_revision
            JOIN resource_semantics s ON s.resource_key=r.resource_key AND s.generation=r.semantic_generation
            WHERE r.resource_key=?''', (grant['resource_key'],)).fetchone()
        if row is None or row['digest'] != proof['digest']:
            return False
        projection = json.loads(row['payload'])
        if not current_html_projection(projection):
            return False
        read_public_archive(row['archive_key'], row['digest'], 10 * 1024 * 1024)
        urls = target.get('initial_urls')
        return (isinstance(urls, list) and len(urls) == 1
                and urls == [url for url, _ in _competition_addresses(projection['text']) if url in urls])
    except (RouteChanged, ValueError, OSError, KeyError, TypeError):
        return False
