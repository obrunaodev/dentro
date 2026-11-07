"""Look up a gazette issuer in a bounded, configured public directory API."""
import hashlib
import json
from urllib.parse import urlencode, urlsplit, urlunsplit

from collectors.banks import normalized, public_url
from collectors.namespaces import url_in_namespace
from collectors.sources import archive_response
from .ingestion_directory_evidence import _directory_row, _items, _object, verify_directory_issuer


def collect_directory_issuer(config, state_name, hierarchy, fetch):
    """Fetch only the configured index, one bounded state frontier and a matching detail."""
    if not isinstance(config, dict) or not isinstance(state_name, str) or not state_name.strip() or not callable(fetch):
        raise ValueError('Invalid issuer directory lookup')
    root_api, root_web = config.get('api_root'), config.get('web_root')
    if not public_url(root_api) or not public_url(root_web):
        raise ValueError('Directory roots must be public HTTPS URLs')
    root = _get(fetch, _query(root_api, {'b_size': '100'}), root_api)
    index = _object(root)
    rows = _items(index)
    if len(rows) != index.get('items_total'):
        return {'state': 'incomplete', 'reason': 'directory_region_index_incomplete'}
    state = normalized(state_name).strip()
    regions = [row for row in rows if isinstance(row.get('title'), str)
               and normalized(row['title']).strip().endswith(' ' + state)]
    if len(regions) != 1:
        return {'state': 'unresolved', 'reason': 'directory_region_ambiguous'}
    region = regions[0].get('@id')
    api_region = _api_url(root_api, root_web, region)
    pages, next_url = [], _query(api_region, {'b_start': '0', 'b_size': '100'})
    for _ in range(3):
        body = _get(fetch, next_url, root_api)
        pages.append(body)
        next_web = _object(body).get('batching', {}).get('next')
        if not next_web:
            break
        next_url = _api_url(root_api, root_web, next_web)
    else:
        return {'state': 'incomplete', 'reason': 'directory_page_budget_exhausted'}
    parts = [part.strip() for part in hierarchy.split('/')]
    if len(parts) < 2:
        return {'state': 'unresolved', 'reason': 'gazette_hierarchy_incomplete'}
    _, _, row = _directory_row(root, pages, state_name, parts[-1])
    if row is None:
        return {'state': 'unresolved', 'reason': 'issuer_not_unique_in_directory'}
    detail_url = _api_url(root_api, root_web, row['@id'])
    detail = _get(fetch, detail_url, root_api)
    proof = verify_directory_issuer(root, pages, detail, state_name, hierarchy)
    if proof is None:
        return {'state': 'unresolved', 'reason': 'directory_issuer_or_parent_conflict'}
    return {'state': 'matched', 'proof': proof, 'archives': {'root': _archive(root),
            'pages': [_archive(body) for body in pages], 'detail': _archive(detail)}}


def _get(fetch, url, root):
    body = fetch(url, timeout=5, permission={'roots': [root], 'exact': []}, limit=10 * 1024 * 1024)
    if not isinstance(body, bytes):
        raise ValueError('Directory returned non-byte content')
    return body


def _api_url(api_root, web_root, observed):
    if not isinstance(observed, str) or not public_url(observed) or not url_in_namespace(observed, web_root):
        raise ValueError('Directory link is outside its configured namespace')
    api, web, target = urlsplit(api_root), urlsplit(web_root), urlsplit(observed)
    if (api.scheme, api.hostname, api.port) != (web.scheme, web.hostname, web.port):
        raise ValueError('Directory API and website must share the verified origin')
    suffix = target.path[len(web.path.rstrip('/')):]
    return urlunsplit((api.scheme, api.netloc, api.path.rstrip('/') + suffix, target.query, ''))


def _query(url, values):
    parts = urlsplit(url)
    if parts.query:
        raise ValueError('Directory root already contains a query')
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(values), ''))


def _archive(body):
    digest = hashlib.sha256(body).hexdigest()
    return {'sha256': digest, 'archive_key': archive_response('issuer_directories', body, digest)}
