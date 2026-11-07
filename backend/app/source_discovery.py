"""Find publication channels starting from unresolved localities rather than known diary URLs."""
import hashlib
import json
import re
import time
from collections import deque
from urllib.error import URLError
from urllib.parse import urljoin, urlsplit

from collectors.banks import normalized, label_matches
from collectors.protocols import Links
from collectors.sources import archive_response, fetch
from .coverage_worker import _diary_links
from .discovery_provider import provider_websites, public_https
from .discovery_registry import DiscoveryRegistry, discovery_job
from .source_registry import SourceRegistry

DISCOVERY_VERSION = 2


def discover_target(repo, target_id, lease):
    """Research one missing source and persist candidates, evidence, failures, and the next attempt."""
    targets, registry = DiscoveryRegistry(repo), SourceRegistry(repo)
    stored = targets.get(target_id)
    if stored is None:
        return None
    target = stored['payload']
    kind, key = discovery_job(target_id, target['kind'])
    if lease['kind'] == 'discovery' and kind in ('institution_discovery', 'official_directory'):
        if stored['next_check_at'] <= int(time.time()):
            from .job_queue import JobQueue
            JobQueue(repo).enqueue(kind, key, {'target_id': target_id}, priority=10)
        return {'routed_to': kind, 'target': target_id}
    policy = registry.dataset('discovery_policy.json')
    if target.get('gazette_lead') is not None:
        from .ingestion_issuer_links import literal_lead_current
        if not literal_lead_current(repo, target):
            result = {'status': 'blocked', 'reason': 'gazette_lead_evidence_unavailable', 'target': target_id}
            targets.record(target_id, 'blocked', result, int(time.time()) + policy['failure_retry_seconds'], lease)
            return result
    if target['kind'] == 'directory':
        definition = next(item for item in policy['official_directories'] if item['id'] == target['directory_id'])
        if 'typed_channel' in definition:
            if (lease.get('kind') != 'official_directory' or not isinstance(lease.get('payload'), dict)
                    or lease['payload'].get('target_id') != target_id):
                raise ValueError('Directory handoff requires its own discovery lease')
            from .ingestion_directory_handoff import request_directory_reader
            from .ingestion_routes import RouteChanged
            try:
                if definition.get('detail_pages') is True and 'detail_reader' in definition:
                    from .ingestion_directory_two_page import scan_directory_details
                    return scan_directory_details(repo, target_id, definition, target, policy, lease, stored.get('result'))
                else:
                    result = request_directory_reader(repo, definition, target, lease)
            except (RouteChanged, ValueError, OSError) as error:
                result = {'handoff_state': 'blocked', 'reason': str(error)[:300], 'complete': False}
                targets.record(target_id, 'blocked', result, int(time.time()) + policy['failure_retry_seconds'], lease)
                return result
            blocked = result.get('handoff_state') == 'blocked'
            delay = policy['failure_retry_seconds'] if blocked else 60 if result.get('pending_detail_urls') else policy['review_retry_seconds']
            targets.record(target_id, 'blocked' if blocked else 'unresolved', result, int(time.time()) + delay, lease)
            return result
        from .institution_inventory import discover_directory
        try:
            result = discover_directory(repo, target, policy, lease, stored.get('result'))
        except (OSError, ValueError) as error:
            result = {**(stored.get('result') or {}), 'complete': False, 'handoff_state': 'blocked',
                      'last_failure': {'error': type(error).__name__, 'message': str(error)[:300]}}
            targets.record(target_id, 'blocked', result, int(time.time()) + policy['failure_retry_seconds'], lease)
            return result
        delay = 60 if result.get('pending_detail_urls') else policy['review_retry_seconds']
        targets.record(target_id, 'needs_review', result, int(time.time()) + delay, lease)
        return result
    frontiers, evidence, errors, lookup_at = _resume_websites(repo, target, policy, stored.get('result'))
    websites = [state['website'] for state in frontiers if state['pending']]
    result = {'provider_evidence': evidence, 'pages': [], 'visited_urls': [], 'candidate_ids': [],
              'errors': errors, 'frontiers': frontiers, 'lookup_checked_at': lookup_at,
              'discovery_version': DISCOVERY_VERSION}
    for website in websites[:policy['max_websites']]:
        _explore_website(registry, target_id, target, website, policy, lease, result)
        state = next(state for state in frontiers if state['website']['url'] == website['url'])
        frontiers.remove(state)
        frontiers.append(state)
        if len(result['visited_urls']) >= policy['max_pages']:
            break
    status = 'needs_review' if result['candidate_ids'] else 'blocked' if result['errors'] and not result['pages'] else 'unresolved'
    delay = policy['review_retry_seconds'] if status == 'needs_review' else policy['failure_retry_seconds'] if status == 'blocked' else policy['unresolved_retry_seconds']
    retry_times = [error['retry_at'] for error in result['errors'] if error.get('retry_at')]
    if retry_times and not result['pages']:
        delay = max(60, min(retry_times) - int(time.time()))
    if result.get('candidates_deferred') or any(state['pending'] for state in result['frontiers']):
        untried = any(state['pending'] and 'attempted_at' not in state for state in frontiers)
        delay = policy['failure_retry_seconds'] if result['errors'] and not result['pages'] and not untried else 60
    targets.record(target_id, status, result, int(time.time()) + delay, lease)
    return {'status': status, 'target': target_id, 'candidates': len(result['candidate_ids'])}


def _resume_websites(repo, target, policy, previous):
    previous = {} if previous is None else previous
    frontiers = previous.get('frontiers', [])
    if previous.get('discovery_version', 1) < DISCOVERY_VERSION:
        # Revisit old roots once: previous label rules could have skipped institutions.
        frontiers = [{'website': state['website'], 'pending': [[state['website']['url'], 0]], 'seen': []}
                     for state in frontiers]
    pending = any(state['pending'] for state in frontiers)
    lookup_at, now = previous.get('lookup_checked_at', 0), int(time.time())
    if pending and now - lookup_at < policy['unresolved_retry_seconds']:
        return frontiers, [], [], lookup_at
    websites, evidence, errors = _find_websites(target, policy, repo)
    if not pending:
        frontiers = []
    known = {state['website']['url'] for state in frontiers}
    frontiers.extend({'website': website, 'pending': [[website['url'], 0]], 'seen': []}
                     for website in websites if website['url'] not in known)
    return frontiers, evidence, errors, now


def _find_websites(target, policy, repo=None):
    websites = [{'url': public_https(url), 'provenance_url': public_https(url)} for url in target['initial_urls']]
    websites = [site for site in websites if site['url']]
    if target['kind'] == 'institution' and websites:
        # Verified institution roots already supply a starting point; external lookup adds no authority.
        return list({site['url']: site for site in websites}.values()), [], []
    if repo is not None:
        websites.extend(_registry_websites(repo, target))
    evidence, errors = [], []
    for provider in policy['providers']:
        try:
            found, trace = provider_websites(target, provider, policy['request_timeout_seconds'], **({'repo': repo} if repo is not None else {}))
            websites.extend(found)
            if trace is not None:
                evidence.append(trace)
        except (OSError, URLError, ValueError, KeyError, TypeError) as exc:
            errors.append({'stage': 'provider', 'provider': provider['id'], 'error': type(exc).__name__,
                           'http_status': getattr(exc, 'code', None), 'retry_at': getattr(exc, 'retry_at', None),
                           'message': str(getattr(exc, 'reason', exc))[:300]})
        finally:
            time.sleep(policy['request_interval_seconds'])
    unique = {site['url']: site for site in websites}
    return list(unique.values()), evidence, errors


def _registry_websites(repo, target):
    if target['kind'] not in ('municipal', 'state'):
        return []
    clause = 'municipality_id=?' if target['kind'] == 'municipal' else 'municipality_id IS NULL'
    values = (target['municipality_id'],) if target['kind'] == 'municipal' else ()
    with repo.connection() as db:
        rows = db.execute("SELECT payload FROM registry_sources WHERE jurisdiction=? AND state=? AND " + clause +
                          " AND authority_status IN ('approved','seeded') ORDER BY CASE WHEN branch=? THEN 0 ELSE 1 END,id LIMIT 5",
                          (target['jurisdiction'], target['state'], *values, target['branch']))
        entries = [json.loads(row['payload']) for row in rows]
    return [{'url': entry['url'], 'provenance_url': entry['provenance_url'],
             'registry_id': entry['id']} for entry in entries if public_https(entry['url'])]


def _explore_website(registry, target_id, target, website, policy, lease, result):
    state = next((item for item in result['frontiers'] if item['website']['url'] == website['url']), None)
    if state is None:
        state = {'website': website, 'pending': [[website['url'], 0]], 'seen': []}
        result['frontiers'].append(state)
    pending, seen, failed = deque(state['pending']), set(state['seen']), []
    state['attempted_at'] = int(time.time())
    coverage = registry.dataset('coverage_policy.json')
    while pending and len(result['visited_urls']) < policy['max_pages']:
        url, depth = pending.popleft()
        if url in seen:
            continue
        result['visited_urls'].append(url)
        try:
            body = fetch(url, timeout=policy['request_timeout_seconds'])
            digest = hashlib.sha256(body).hexdigest()
            archive = archive_response('discovery_pages', body, digest)
            trace = {'url': url, 'sha256': digest, 'archive_key': archive}
            result['pages'].append(trace)
            parent = {'id': target_id, 'url': url, 'jurisdiction': target['jurisdiction'],
                      'branch': target['branch'], 'geography': {key: target[key] for key in ('jurisdiction', 'state', 'municipality_id')}}
            _register_candidates(registry, parent, body, coverage, target_id, website, trace, lease, result, policy)
            if result.get('candidates_deferred'):
                pending.appendleft((url, depth))
                break
            seen.add(url)
            if depth < policy['max_depth']:
                pending.extend((link, depth + 1) for link in _navigation(url, body, policy))
        except (OSError, URLError, ValueError) as exc:
            result['errors'].append({'stage': 'website', 'url': url, 'error': type(exc).__name__, 'message': str(exc)[:300]})
            failed.append((url, depth))
        time.sleep(policy['request_interval_seconds'])
    state.update(pending=[list(item) for item in dict.fromkeys(tuple(item) for item in [*pending, *failed])
                          if item[0] not in seen], seen=sorted(seen))


def _register_candidates(registry, parent, body, coverage, target_id, website, trace, lease, result, policy):
    candidates = [*_contest_archives(parent, body), *_diary_links(parent, body, coverage),
                  *_linked_institutions(parent, body, policy)]
    for candidate in candidates:
        candidate['discovery_target_id'] = target_id
        candidate['discovery_evidence'] = {'website_lookup': website, 'official_link': trace}
        identity = registry.identity_for(candidate)
        if identity is None:
            if result.get('new_candidates', 0) >= policy['max_candidates']:
                result['candidates_deferred'] = True
                continue
            registry.discover(candidate, lease=lease)
            identity = registry.identity_for(candidate)
            result['new_candidates'] = result.get('new_candidates', 0) + 1
        if candidate['kind'] == 'institution':
            _queue_institution_target(registry.repo, candidate, identity, lease)
        if identity not in result['candidate_ids']:
            result['candidate_ids'].append(identity)


def _navigation(url, body, policy):
    parser = Links()
    parser.feed(body.decode('utf-8', errors='replace'))
    terms = [normalized(term) for term in policy['navigation_terms']]
    return [link for href, label, _ in parser.links
            if any(term in normalized(label) for term in terms)
            and (link := public_https(urljoin(url, href))) is not None]


def _contest_archives(parent, body):
    """Discover same-site concurso archives without granting authority to external links."""
    parser = Links()
    parser.feed(body.decode('utf-8', errors='replace'))
    found = {}
    for href, label, _ in parser.links:
        if not re.search(r'\bconcursos?(?: publicos?)?\b', normalized(label)) or len(label) > 160:
            continue
        url = public_https(urljoin(parent['url'], href).split('#')[0])
        if (url is None or urlsplit(url).hostname != urlsplit(parent['url']).hostname
                or urlsplit(url).path.lower().endswith(('.pdf', '.zip'))):
            continue
        key = hashlib.sha256((url + parent['id']).encode()).hexdigest()[:24]
        found[url] = {'id': key, 'label': label, 'url': url, 'kind': 'institution',
            'jurisdiction': parent['jurisdiction'], 'branch': parent['branch'],
            'geography': parent['geography'], 'status': 'discovered', 'authority_status': 'pending',
            'collection_status': 'unvalidated', 'definition': None, 'provenance_url': parent['url'],
            'discovered_from': parent['id'], 'geography_status': 'inherited_unconfirmed'}
    return list(found.values())


def _linked_institutions(parent, body, policy):
    # Only a directory explicitly reached through the institution's navigation can expand
    # the institution inventory; ordinary news articles cannot grant publisher authority.
    path = normalized(urlsplit(parent['url']).path).replace('-', ' ').replace('_', ' ')
    if not any(normalized(term) in path for term in policy.get('institution_directory_terms', [])):
        return []
    parser = Links()
    parser.feed(body.decode('utf-8', errors='replace'))
    found = []
    for href, label, _ in parser.links:
        url = public_https(urljoin(parent['url'], href))
        if url is None or not label_matches(policy['institution_label_pattern'], label):
            continue
        found.append({'id': hashlib.sha256((url + parent['id']).encode()).hexdigest()[:24],
            'label': label, 'url': url, 'kind': 'institution', 'jurisdiction': parent['jurisdiction'],
            'branch': parent['branch'], 'geography': parent['geography'], 'status': 'discovered',
            'authority_status': 'pending', 'collection_status': 'unvalidated', 'definition': None,
            'provenance_url': parent['url'], 'discovered_from': parent['id'], 'geography_status': 'inherited_unconfirmed'})
    return found


def _queue_institution_target(repo, candidate, identity, lease):
    from .job_queue import verify_lease
    payload = {'kind': 'institution', 'jurisdiction': candidate['jurisdiction'], 'branch': candidate['branch'],
               'state': candidate['geography']['state'], 'municipality_id': candidate['geography']['municipality_id'],
               'label': candidate['label'], 'initial_urls': [candidate['url']], 'registry_id': identity}
    with repo.connection() as db:
        verify_lease(db, lease)
        db.execute("""INSERT INTO discovery_targets(id,payload,status) VALUES (?,?,'unresolved')
            ON CONFLICT(id) DO NOTHING""", ('institution:' + identity, json.dumps(payload, ensure_ascii=False)))
