"""Verify publication endpoints and retain observed diary links as unapproved candidates."""
import hashlib
import json
import time
from datetime import datetime, timezone
from urllib.parse import urljoin
from urllib.error import URLError, HTTPError

from collectors.banks import normalized, public_url
from collectors.protocols import Links
from collectors.sources import fetch, archive_response
from collectors.text_links import public_content_url
from .source_registry import SourceRegistry


def check_source(repo, source_id, lease):
    """Record reachability and discovered links without claiming verified extraction coverage."""
    registry = SourceRegistry(repo)
    entry = registry.get(source_id)
    if entry is None:
        raise ValueError('Unknown registry source')
    if entry['authority_status'] not in ('seeded', 'approved'):
        return None
    policy = registry.dataset('coverage_policy.json')
    checked = datetime.now(timezone.utc).isoformat()
    url = entry['url']
    url = 'https://' + url[7:] if url.startswith('http://') else url
    try:
        body = fetch(url, timeout=15)
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('registry_' + entry['id'], body, digest)
        candidates = _diary_links({**entry, 'url': url}, body, policy)
        entry['endpoint_verification'] = {'status': 'reachable', 'checked_at': checked,
                                         'sha256': digest, 'archive_key': archive}
        entry['status'] = 'reachable'
        delay = policy['verify_after_seconds']
    except (OSError, URLError, HTTPError, ValueError) as exc:
        candidates = []
        entry['endpoint_verification'] = {'status': 'failed', 'checked_at': checked, 'error': type(exc).__name__,
                                         'http_status': exc.code if isinstance(exc, HTTPError) else None}
        entry['status'] = 'unavailable'
        delay = policy['failure_after_seconds']
    registry.revise(entry, entry['revision'], 'endpoint_verification', int(time.time()) + delay, lease=lease)
    for candidate in candidates:
        candidate['discovery_evidence'] = {'official_link': {'url': url, 'archive_key': archive, 'sha256': digest}}
    inserted = sum(registry.discover(candidate, lease=lease) for candidate in candidates)
    return {'source': source_id, 'status': entry['status'], 'discovered': inserted}


def _diary_links(parent, body, policy):
    parser = Links()
    parser.feed(body.decode('utf-8', errors='replace'))
    terms = [normalized(term) for term in policy['gazette_terms']]
    found = {}
    for href, label, attributes in parser.links:
        if not any(term in normalized(label) for term in terms):
            continue
        url = public_content_url(urljoin(parent['url'], href).split('#')[0])
        if url is None or not public_url(url) or url == parent['url'] or len(label) > 160:
            continue
        if any(char.isdigit() for char in label) or url.lower().split('?')[0].endswith(('.pdf', '.zip', '.jpg', '.png')):
            continue
        identity = json.dumps([url, parent['jurisdiction'], parent['branch'], parent['geography']], sort_keys=True)
        source_id = hashlib.sha256(identity.encode()).hexdigest()[:24]
        # An observed link supplies discovery provenance, not proof of the publisher's jurisdiction or authority.
        found[source_id] = {'id': source_id, 'label': label, 'url': url,
            'jurisdiction': parent['jurisdiction'], 'branch': parent['branch'], 'kind': 'gazette',
            'geography': parent['geography'], 'status': 'discovered', 'authority_status': 'pending',
            'collection_status': 'unvalidated', 'definition': None, 'provenance_url': parent['url'],
            'discovered_from': parent['id'], 'geography_status': 'inherited_unconfirmed'}
        if len(found) >= policy['max_discovered_links']:
            break
    return list(found.values())
