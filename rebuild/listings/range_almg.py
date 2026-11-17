"""Enumerate the ALMG official gazette through its public OpenAPI listing."""
from datetime import date
from html.parser import HTMLParser
import re
import time
from urllib.parse import urlencode, urlsplit

from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import decode
from rebuild.listings.range_http import MAX_RESPONSE, SourceFailure


PAGE_SIZE = 20
MAX_PAGES = 20
ALL_TYPES = '5533'


class _Link(HTMLParser):
    def __init__(self, tag, attribute, base, target):
        super().__init__()
        self.tag, self.attribute, self.base, self.target = tag, attribute, base, target
        self.found = False

    def handle_starttag(self, tag, attrs):
        if tag != self.tag or self.found:
            return
        values = [value for key, value in attrs if key == self.attribute]
        if len(values) != 1 or not values[0]:
            return
        try:
            self.found = canonical_url(values[0], self.base) == self.target
        except ValueError:
            pass


def _require_link(response, target, *, tag='a', attribute='href'):
    parser = _Link(tag, attribute, response.url, target)
    parser.feed(response.raw.decode('utf-8'))
    parser.close()
    if not parser.found:
        raise SourceFailure('almg_reviewed_route_not_linked')


def _read(fetch, url, *, parent=None, headers=None, final_url=None):
    response = fetch(url, parent=parent, headers=headers)
    if response.url != (final_url or url) or response.status != 200 or not response.raw:
        raise SourceFailure('almg_unexpected_archive_response')
    return response


def _reviewed_path(profile, key):
    value = profile.get(key)
    if not isinstance(value, str) or not re.fullmatch(r'/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)+', value):
        raise SourceFailure('almg_reviewed_path_required')
    return value


def _discover(root, fetch, profile):
    portal_url = canonical_url(profile.get('open_data_url'))
    origin = 'https://' + urlsplit(portal_url).hostname
    landing_url = origin + _reviewed_path(profile, 'open_data_landing_path')
    docs_url = origin + _reviewed_path(profile, 'docs_path')
    schema_url = origin + _reviewed_path(profile, 'schema_path')
    archive_path = _reviewed_path(profile, 'archive_path')
    if portal_url != origin + '/' or urlsplit(portal_url).hostname not in profile['hosts']:
        raise SourceFailure('almg_reviewed_open_data_origin_required')
    _require_link(_read(fetch, root), portal_url)
    _require_link(_read(fetch, portal_url, parent=root, final_url=landing_url), docs_url)
    docs = _read(fetch, docs_url, parent=landing_url)
    _require_link(docs, schema_url, tag='elements-api', attribute='apidescriptionurl')
    schema = decode(_read(fetch, schema_url, parent=docs_url).raw)
    paths = schema.get('paths') if isinstance(schema, dict) else None
    operation = paths.get(archive_path) if isinstance(paths, dict) else None
    servers = schema.get('servers') if isinstance(schema, dict) else None
    if (not isinstance(operation, dict) or not isinstance(operation.get('get'), dict)
            or not isinstance(servers, list)
            or not any(isinstance(server, dict) and server.get('url') == origin for server in servers)):
        raise SourceFailure('almg_openapi_archive_route_changed')
    return schema_url, origin + archive_path


def _page(raw, number, expected_total):
    envelope = decode(raw)
    page = envelope.get('list') if isinstance(envelope, dict) else None
    if not isinstance(page, dict):
        raise SourceFailure('almg_invalid_archive_envelope')
    total, pages = page.get('numeroOcorrencias'), page.get('totalPaginas')
    if (any(type(page.get(key)) is not int for key in
            ('numeroOcorrencias', 'totalPaginas', 'numeroPagina', 'tamanhoPagina'))
            or not 0 <= total <= MAX_PAGES * PAGE_SIZE
            or pages != (total + PAGE_SIZE - 1) // PAGE_SIZE
            or page['numeroPagina'] != number or page['tamanhoPagina'] != PAGE_SIZE
            or expected_total is not None and expected_total != total):
        raise SourceFailure('almg_invalid_archive_pagination')
    # The publisher omits lista when its count is zero.
    rows = page.get('lista', [] if total == 0 else None)
    remaining = max(0, total - (number - 1) * PAGE_SIZE)
    if not isinstance(rows, list) or len(rows) != min(PAGE_SIZE, remaining):
        raise SourceFailure('almg_incomplete_archive_page')
    return total, pages, rows


def _document(row, window, listing, pdf_host):
    metadata = row.get('metadados') if isinstance(row, dict) else None
    file_type = row.get('tipo') if isinstance(row, dict) else None
    if not isinstance(metadata, dict) or not isinstance(file_type, dict):
        raise SourceFailure('almg_invalid_archive_row')
    day, title = metadata.get('data'), metadata.get('evento')
    identifier, size, url = row.get('id'), row.get('tamanho'), row.get('url')
    if (not isinstance(day, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day)
            or not window[0] <= date.fromisoformat(day) <= window[1]
            or not isinstance(title, str) or not title.strip() or len(title) > 500
            or type(identifier) is not int or identifier < 1
            or type(size) is not int or not 1 <= size <= MAX_RESPONSE
            or file_type.get('mimeType') != 'application/pdf'
            or canonical_url(url) != url or urlsplit(url).hostname != pdf_host
            or not urlsplit(url).path.endswith('.pdf') or urlsplit(url).query):
        raise SourceFailure('almg_invalid_archive_document')
    return {'id': identifier, 'date': day, 'title': title, 'url': listing, 'listing_url': listing,
            'pdf_url': url, 'pdf_parent': listing, 'pdf_size': size}


def _enumerate(window, fetch, profile, parent, route, result):
    parameters = {'ini': window[0].strftime('%Y%m%d'), 'fim': window[1].strftime('%Y%m%d'),
                  'tipos': ALL_TYPES, 'tp': PAGE_SIZE}
    total, numbers, listings = None, set(), []
    for number in range(1, MAX_PAGES + 1):
        url = route + '?' + urlencode({**parameters, 'p': number})
        try:
            response = _read(fetch, url, parent=parent, headers={'Accept': 'application/json'})
            total, pages, rows = _page(response.raw, number, total)
            documents = [_document(row, window, url, profile['pdf_host']) for row in rows]
            identifiers = {item['id'] for item in documents}
            if len(identifiers) != len(documents) or identifiers & numbers:
                raise SourceFailure('almg_duplicate_archive_document')
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': url})
            return
        numbers.update(identifiers)
        result['editions'].extend(documents)
        listings.append(url)
        if number >= pages:
            result['archive_coverage'].append({'kind': 'official_gazette_edition_index',
                                               'status': 'complete', 'url': route, 'listing_urls': listings,
                                               'window': [day.isoformat() for day in window],
                                               'document_count': total})
            return
        time.sleep(1)  # The publisher requires at least one second between API requests.


def scan_almg(root, window, fetch, *, profile):
    """Return ALMG edition and errata index coverage for an inclusive date window."""
    if (not isinstance(window, tuple) or len(window) != 2
            or any(type(day) is not date for day in window) or not 0 <= (window[1] - window[0]).days <= 365
            or not callable(fetch) or not isinstance(profile, dict) or not isinstance(profile.get('hosts'), list)
            or not isinstance(profile.get('pdf_host'), str) or profile['pdf_host'] not in profile['hosts']):
        raise SourceFailure('almg_invalid_archive_scan')
    result = {'editions': [], 'publications': [], 'gaps': [], 'archive_coverage': []}
    parent, route = _discover(canonical_url(root), fetch, profile)
    time.sleep(1)
    _enumerate(window, fetch, profile, parent, route, result)
    return result
