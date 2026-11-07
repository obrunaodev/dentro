"""Verify a paginated official directory against a gazette's explicit issuer hierarchy."""
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

from collectors.banks import normalized, public_url
from .ingestion_employers import issuer_name_key


def verify_directory_issuer(root, pages, detail, state_name, hierarchy):
    """Match a unique issuer and administrative parent across archived directory pages."""
    if not isinstance(root, bytes) or not isinstance(detail, bytes) or not isinstance(pages, list):
        raise ValueError('Invalid directory evidence bytes')
    if not isinstance(state_name, str) or not state_name.strip() or not isinstance(hierarchy, str):
        raise ValueError('Invalid directory issuer scope')
    parts = [part.strip() for part in hierarchy.split('/')]
    if len(parts) < 2 or any(not part for part in parts):
        return None
    directory, payloads, item = _directory_row(root, pages, state_name, parts[-1])
    if item is None:
        return None
    document = _object(detail)
    if document.get('@id') != item.get('@id') or issuer_name_key(document.get('title', '')) != issuer_name_key(parts[-1]):
        return None
    fields = _detail_fields(document)
    if (fields is None or issuer_name_key(fields['name']) != issuer_name_key(parts[-1])
            or issuer_name_key(fields['parent']) != issuer_name_key(parts[-2])):
        return None
    return {'issuer': fields['name'], 'parent': fields['parent'], 'website_literal': fields['website'],
            'directory_url': directory, 'detail_url': item['@id'],
            'root_sha256': hashlib.sha256(root).hexdigest(),
            'page_sha256': [hashlib.sha256(page).hexdigest() for page in pages],
            'detail_sha256': hashlib.sha256(detail).hexdigest(), 'directory_items': len(payloads)}


def _directory_row(root, pages, state_name, issuer):
    index = _object(root)
    roots = _items(index)
    if len(roots) != index.get('items_total'):
        return None, [], None
    state_key = normalized(state_name).strip()
    regions = [item for item in roots if isinstance(item.get('title'), str)
               and normalized(item['title']).strip().endswith(' ' + state_key)]
    if len(regions) != 1 or not public_url(regions[0].get('@id')) or not pages:
        return None, [], None
    directory = regions[0]['@id']
    items, seen, expected, previous = [], set(), None, None
    for body in pages:
        page = _object(body)
        if not _page_matches(page, directory, expected, previous):
            return directory, [], None
        expected = page['items_total'] if expected is None else expected
        previous = page.get('batching', {}).get('next')
        for row in _items(page):
            url = row.get('@id')
            if not public_url(url) or url in seen or not url.startswith(directory + '/'):
                return directory, [], None
            seen.add(url)
            items.append(row)
    if previous is not None or len(items) != expected:
        return directory, items, None
    matches = [row for row in items if isinstance(row.get('title'), str)
               and issuer_name_key(row['title']) == issuer_name_key(issuer)]
    return directory, items, matches[0] if len(matches) == 1 else None


def _page_matches(page, directory, expected, previous):
    canonical = page.get('@id')
    url = page.get('batching', {}).get('@id')
    if url is None and expected is None:
        return (canonical == directory and type(page.get('items_total')) is int
                and len(_items(page)) == page['items_total'])
    if (not isinstance(canonical, str) or canonical.rstrip('/') != directory.rstrip('/')
            or not isinstance(url, str) or url.split('?', 1)[0].rstrip('/') != directory.rstrip('/')):
        return False
    if expected is None and parse_qs(urlsplit(url).query).get('b_start', ['0']) != ['0']:
        return False
    if expected is not None and (page.get('items_total') != expected or previous != url):
        return False
    return type(page.get('items_total')) is int and page['items_total'] >= 0


def _detail_fields(document):
    blocks, layout = document.get('blocks'), document.get('blocks_layout')
    if not isinstance(blocks, dict) or not isinstance(layout, dict) or not isinstance(layout.get('items'), list):
        return None
    ordered = [blocks.get(key, {}).get('plaintext') for key in layout['items']]
    required = {'nome da instituicao:': 'name', 'url:': 'website', 'vinculacao administrativa:': 'parent'}
    fields = {}
    for index, value in enumerate(ordered[:-1]):
        if not isinstance(value, str) or normalized(value).strip() not in required:
            continue
        field = required[normalized(value).strip()]
        if field in fields or not isinstance(ordered[index + 1], str) or not ordered[index + 1].strip():
            return None
        fields[field] = ordered[index + 1].strip()
    return fields if set(fields) == set(required.values()) else None


def _object(body):
    if not isinstance(body, bytes) or not 1 <= len(body) <= 10 * 1024 * 1024:
        raise ValueError('Invalid bounded directory response')
    value = json.loads(body)
    if not isinstance(value, dict):
        raise ValueError('Directory response must be an object')
    return value


def _items(value):
    rows = value.get('items')
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows) or len(rows) > 1000:
        raise ValueError('Invalid directory page items')
    return rows
