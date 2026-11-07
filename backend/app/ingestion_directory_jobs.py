"""Schedule finite independent directory checks for scoped gazette issuers."""
import json
import hashlib
import time

from collectors.deadline_fetch import fetch
from collectors.sources import archive_response
from .discovery_provider import public_https
from .ingestion_directory_lookup import collect_directory_issuer
from .ingestion_record_context import record_context, require_record_context
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import encode, identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease


def request_issuer_directory(db, repo, source, record, revision, selected):
    """Coalesce one lookup for the configured regions and current official observation."""
    definition = selected.get(source)
    if not isinstance(definition, dict):
        return {'state': 'waiting', 'reason': 'selected_source_unavailable'}
    states = definition.get('research_context', {}).get('states', [])
    if (not isinstance(states, list) or len(states) > 3 or any(not isinstance(item, dict)
            or not isinstance(item.get('name'), str) or not item['name'].strip() or len(item['name']) > 100 for item in states)):
        return {'state': 'waiting', 'reason': 'invalid_selected_regions'}
    names = sorted({item['name'].strip() for item in states})
    if not names:
        return {'state': 'waiting', 'reason': 'no_state_selected_for_directory'}
    policy = db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()
    config = json.loads(policy['payload']).get('independent_issuer_directory') if policy else None
    if not isinstance(config, dict):
        return {'state': 'waiting', 'reason': 'independent_directory_not_configured'}
    fence = capture_routes(db, ['shared-resources', 'source:' + source], 'v2')
    payload = {'source_id': source, 'record_key': record['record_key'], 'record_revision': revision,
               'states': names, 'config': config, '_ingestion_fence': fence}
    key = identity({'source': source, 'record': record['record_key'], 'revision': revision,
                    'states': names, 'config': config})
    db.execute('''INSERT INTO ingestion_issuer_directory_searches VALUES (?,?,?,?,?,'queued',?)
        ON CONFLICT(id) DO NOTHING''', (key, source, record['record_key'], revision, encode(payload), int(time.time())))
    row = db.execute('SELECT state,payload,updated_at FROM ingestion_issuer_directory_searches WHERE id=?', (key,)).fetchone()
    if row['state'] in ('unresolved', 'incomplete', 'ambiguous') and int(time.time()) - row['updated_at'] >= 86400:
        db.execute("UPDATE ingestion_issuer_directory_searches SET state='queued',payload=?,updated_at=? WHERE id=?",
                   (encode(payload), int(time.time()), key))
        row = {'state': 'queued'}
    if row['state'] == 'queued':
        job_key = 'issuer-directory:' + key
        job_payload = {**payload, 'search_id': key}
        JobQueue(repo).enqueue('ingestion_issuer_directory', job_key, job_payload, priority=40, transaction=db)
        previous = db.execute('SELECT state,updated_at FROM worker_jobs WHERE job_key=?', (job_key,)).fetchone()
        if previous is not None and previous['state'] == 'dead' and int(time.time()) - previous['updated_at'] >= 86400:
            db.execute('''UPDATE worker_jobs SET state='queued',payload=?,attempts=0,available_at=?,last_error=NULL,
                lease_token=NULL,lease_until=NULL,updated_at=? WHERE job_key=? AND state='dead' ''',
                (encode(job_payload), int(time.time()), int(time.time()), job_key))
    return {'state': row['state'], 'search_id': key}


def run_issuer_directory(repo, job):
    """Check selected state directories and retain evidence without approving a publisher."""
    context = record_context(repo, job)
    payload, record = job['payload'], context['record']
    hierarchy = record.get('institution')
    if (not isinstance(hierarchy, str) or record.get('field_evidence', {}).get('institution', {}).get('literal') != hierarchy):
        results = [{'state': 'unresolved', 'reason': 'gazette_hierarchy_unverified'}]
    else:
        results = [collect_directory_issuer(payload['config'], state, hierarchy, fetch) for state in payload['states']]
    matches = [result for result in results if result['state'] == 'matched']
    state = directory_result_state(results)
    result = {'state': state, 'regions': payload['states'], 'results': results}
    homepage = _fetch_homepage(context, matches[0]) if state == 'matched' else None
    with transaction(repo) as db:
        guard_routes(db, job['kind'], payload)
        require_record_context(db, context)
        policy = db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()
        if policy is None or json.loads(policy['payload']).get('independent_issuer_directory') != payload['config']:
            raise RouteChanged('Independent directory configuration changed')
        verify_lease(db, job)
        db.execute('UPDATE ingestion_issuer_directory_searches SET state=?,payload=?,updated_at=? WHERE id=?',
                   (state, encode(result), int(time.time()), payload['search_id']))
        registered = _register_employer(db, repo, context, payload, result, matches[0], homepage) if homepage else None
        row = db.execute('SELECT payload FROM ingestion_issuer_followups WHERE source_id=? AND record_key=?',
                         (payload['source_id'], payload['record_key'])).fetchone()
        if row is not None:
            followup = json.loads(row['payload'])
            followup['independent_directory'] = {'state': state, 'search_id': payload['search_id'],
                                                 'verified_registry_id': registered}
            db.execute('UPDATE ingestion_issuer_followups SET payload=?,updated_at=? WHERE source_id=? AND record_key=?',
                       (encode(followup), int(time.time()), payload['source_id'], payload['record_key']))
        db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,last_error=NULL,updated_at=? WHERE id=?",
                   (int(time.time()), job['id']))
    return Acknowledged('issuer_directory_' + state)


def directory_result_state(results):
    """Do not authorize a unique match while another requested region is incomplete."""
    if not isinstance(results, list) or any(not isinstance(item, dict) or item.get('state') not in
            ('matched', 'unresolved', 'incomplete') for item in results):
        raise ValueError('Invalid directory lookup results')
    matches = sum(item['state'] == 'matched' for item in results)
    return ('incomplete' if any(item['state'] == 'incomplete' for item in results)
            else 'matched' if matches == 1 else 'ambiguous' if matches > 1 else 'unresolved')


def _fetch_homepage(context, match):
    if context['publisher']['jurisdiction'] != 'federal' or context['publisher']['branch'] != 'executive':
        return None
    url = public_https(match['proof']['website_literal'])
    if url is None:
        return None
    body = fetch(url, timeout=5, permission={'roots': [url], 'exact': []}, limit=10 * 1024 * 1024)
    from .ingestion_directory_authority import homepage_names_issuer
    if not homepage_names_issuer(body, match['proof']['issuer']):
        return None
    digest = hashlib.sha256(body).hexdigest()
    return {'url': url, 'sha256': digest, 'archive_key': archive_response('issuer_homepages', body, digest)}


def _register_employer(db, repo, context, payload, result, match, homepage):
    from .ingestion_authority import _authority_fingerprint, publisher_scope
    from .ingestion_directory_authority import METHOD, verify_directory_authority
    from .source_registry import SourceRegistry
    publisher, directory = context['publisher'], match['proof']
    organization = 'organization:' + identity({'directory': payload['config']['api_root'], 'detail': directory['detail_url']})
    source = 'directory_' + identity({'url': homepage['url'], 'scope': publisher_scope(publisher)})[:40]
    candidate = {'id': source, 'label': directory['issuer'], 'url': homepage['url'], 'kind': 'institution',
        'jurisdiction': publisher['jurisdiction'], 'branch': publisher['branch'], 'geography': publisher['geography'],
        'definition': None, 'status': 'discovered', 'provenance_url': directory['detail_url'], 'institution_id': organization}
    registry = SourceRegistry(repo)
    registry.discover(candidate, transaction=db)
    row = db.execute('SELECT payload,revision,authority_status FROM registry_sources WHERE id=?', (source,)).fetchone()
    if row is None or row['authority_status'] == 'rejected':
        return None
    stored = json.loads(row['payload'])
    if row['authority_status'] == 'approved':
        return source if stored.get('institution_id') == organization else None
    proof = {'method': METHOD, 'search_id': payload['search_id'], 'search_hash': identity(result),
        'directory_config_hash': identity(payload['config']), 'record_source_id': context['source_id'],
        'record_key': context['record_key'], 'record_revision': context['record_revision'],
        'parent_source_id': context['registry_id'], 'parent_authority_fingerprint': _authority_fingerprint(publisher),
        'state_name': next(state for state, item in zip(payload['states'], result['results']) if item is match),
        'organization_id': organization, 'legal_name': directory['issuer'], 'homepage': homepage}
    candidate.update(authority_status='approved', authority_evidence=proof)
    if verify_directory_authority(db, candidate, proof) != context['registry_id']:
        return None
    db.execute('INSERT INTO ingestion_organizations VALUES (?,?) ON CONFLICT DO NOTHING',
               (organization, encode({'name': directory['issuer'], 'scope': publisher_scope(candidate)})))
    registry.revise(candidate, row['revision'], 'independent_directory_issuer', transaction=db)
    return source
