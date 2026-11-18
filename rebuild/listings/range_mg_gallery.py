"""Read SEPLAG document galleries and recover legacy search links."""
import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _in_scope, _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_http import SourceFailure


CATEGORY = 'shs_term_node_tid_depth'
FIELDS = {'texto', CATEGORY, 'field_tags_tid', 'data_filter[min]', 'data_filter[max]'}
LEGACY_DATES = {f'{prefix}[{bound}][date]' for prefix in ('data_filter', 'date_filter')
                for bound in ('min', 'max')}
TAG_SUFFIX = r' \([1-9]\d{0,9}\)'
VIEW = 'div.view-id-documentos_domain'
MAX_GALLERY_PAGES = 40


def _search_fields(response, reader):
    target = urlsplit(response.url).path
    forms = [node for node in _nodes(reader, _selector('form'))
             if node['attrs'].get('action') == target and node['attrs'].get('method') == 'get']
    if len(forms) != 1:
        raise SourceFailure('active_mg_search_form_unverified')
    fields = _nodes(reader, _selector('input[name]'), forms[0]) + _nodes(reader, _selector('select[name]'), forms[0])
    selected = {node['attrs']['name']: node for node in fields if node['attrs']['name'] in FIELDS}
    if FIELDS != set(selected) or len([node for node in fields if node['attrs']['name'] in FIELDS]) != len(FIELDS):
        raise SourceFailure('active_mg_search_form_unverified')
    return selected


def _form(response):
    return _search_fields(response, read_archive_html(response))['field_tags_tid']['attrs']


def _verify_filters(response, reader, filters):
    fields = _search_fields(response, reader)
    for name in FIELDS - {CATEGORY}:
        values = [values[0] for key, values in filters.items()
                  if key == name or key in LEGACY_DATES and key.replace('date_filter', 'data_filter').removesuffix('[date]') == name]
        if len(values) > 1 or fields[name]['attrs'].get('value', '') != (values[0] if values else ''):
            raise SourceFailure('active_mg_gallery_selected_filters_mismatch')
    category = fields[CATEGORY]
    current = [node['attrs'].get('value') for node in _nodes(reader, _selector('option[selected]'), category)]
    if current != filters.get(CATEGORY, ['All']):
        raise SourceFailure('active_mg_gallery_selected_filters_mismatch')


def _current_tag(fetch, scope, reference, field, term):
    autocomplete = field['attrs'].get('data-autocomplete-path', '')
    route = urlsplit(scope)
    if not re.fullmatch(re.escape(route.path) + r'/entity_reference_autocomplete/taxonomy_term/default/[A-Za-z0-9_-]{32,64}', autocomplete):
        raise SourceFailure('active_mg_search_autocomplete_unverified')
    label = re.sub(TAG_SUFFIX + r'$', '', term).strip()
    suggest = scope.removesuffix(route.path) + autocomplete + '?' + urlencode({'q': label})
    response = fetch(suggest, parent=reference.url, limit=64 * 1024)
    if response.url != suggest or response.status != 200:
        raise SourceFailure('active_mg_search_autocomplete_unverified')
    rows = json.loads(response.raw)
    if not isinstance(rows, list) or len(rows) > 25:
        raise SourceFailure('active_mg_search_autocomplete_unverified')
    exact = [row['value'] for row in rows if isinstance(row, dict) and isinstance(row.get('label'), str)
             and isinstance(row.get('value'), str) and normalized(row['label']) == normalized(label)
             and re.fullmatch(re.escape(row['label']) + TAG_SUFFIX, row['value'])
             and (not re.search(TAG_SUFFIX + r'$', term) or normalized(term) == normalized(row['value']))]
    if len(exact) != 1:
        raise SourceFailure('active_mg_search_term_unverified')
    return exact[0], response.url


def recover_gallery(fetch, url, scope, reference, error):
    """Retry a broken legacy gallery with the exact filter supported by the current official form."""
    if str(error) != 'http_500' or reference is None:
        raise error
    page, legacy = _page_route(url, scope)
    dates_used = set(legacy).intersection(LEGACY_DATES)
    if (page or any(legacy[key] != [''] for key in dates_used)
            or not dates_used and not legacy.get('field_tags_tid', [''])[0]):
        raise error
    term = legacy.get('field_tags_tid', [''])[0]
    text = legacy.get('texto', [''])[0]
    category = legacy.get(CATEGORY, ['All'])[0]
    reader = read_archive_html(reference)
    fields = _search_fields(reference, reader)
    categories = _nodes(reader, _selector('option[value]'), fields[CATEGORY])
    if (len(term) > 128 or len(text) > 256 or category != 'All'
            and category not in {node['attrs']['value'] for node in categories}):
        raise error
    parent = reference.url
    if term:
        term, parent = _current_tag(fetch, scope, reference, fields['field_tags_tid'], term)
    query = urlencode({'texto': text, CATEGORY: category, 'field_tags_tid': term,
                       'data_filter[min]': legacy.get('data_filter[min]', [''])[0],
                       'data_filter[max]': legacy.get('data_filter[max]', [''])[0]})
    target = url.partition('?')[0] + '?' + query
    if _page_route(target, scope) == (page, legacy):
        raise error
    recovered = fetch(target, parent=parent)
    if recovered.url != target or recovered.status != 200 or _form(recovered).get('value') != term:
        raise SourceFailure('active_mg_search_result_scope_unverified')
    return recovered


def gallery_rows(reader, scope, response, view=None, *, strict=False):
    """Extract official document and PDF links from the reviewed gallery rows."""
    rows = []
    for row in _nodes(reader, _selector('div.views-row'), view):
        names = _nodes(reader, _selector('div.views-field-name'), row)
        if len(names) != 1 and not strict:
            continue
        links = _nodes(reader, _selector('a[hreflang=pt-br]'), names[0]) if len(names) == 1 else []
        if len(links) != 1:
            raise SourceFailure('active_mg_document_title_unverified')
        title = ' '.join(''.join(links[0]['text']).split())
        url = _url(links[0], response.url)
        if not title or not _in_scope(url, scope + '/documento') or urlsplit(url).query:
            raise SourceFailure('active_mg_document_scope_unverified')
        targets = {_url(node, response.url) for node in _nodes(reader, _selector('a.file-download'), row)}
        pdfs = sorted(target for target in targets if _in_scope(target, 'https://www.mg.gov.br/system/files/media/')
                      and urlsplit(target).path.lower().endswith('.pdf') and not urlsplit(target).query)
        rows.append({'title': title, 'url': url, 'pdf_urls': pdfs})
    return rows


def _page_route(url, scope):
    if url.partition('?')[0] != scope + '/busca-documentos':
        raise SourceFailure('active_mg_gallery_route_unverified')
    parameters = parse_qs(urlsplit(url).query, keep_blank_values=True, max_num_fields=12)
    page = parameters.pop('page', ['0'])
    indexed = parameters.pop(CATEGORY + '[0]', None)
    if indexed is not None:
        if CATEGORY in parameters:
            raise SourceFailure('active_mg_gallery_filters_unverified')
        # Drupal's pager serializes a selected scalar category as a one-element array.
        parameters[CATEGORY] = indexed
    if (len(page) != 1 or not re.fullmatch(r'0|[1-9][0-9]{0,3}', page[0])
            or set(parameters) - FIELDS - LEGACY_DATES
            or not any(parameters.get(field, [''])[0].strip() for field in ('texto', 'field_tags_tid'))):
        raise SourceFailure('active_mg_gallery_filters_unverified')
    if any(len(values) != 1 for values in parameters.values()):
        raise SourceFailure('active_mg_gallery_filters_unverified')
    return int(page[0]), parameters


def _pager(reader, view, response, scope, page, filters):
    pagers = _nodes(reader, _selector('ul.js-pager__items'), view)
    if not pagers:
        if page or _nodes(reader, _selector('a[rel=next]'), view) or _nodes(reader, _selector('nav'), view):
            raise SourceFailure('active_mg_gallery_pager_unverified')
        return None, None
    if len(pagers) != 1:
        raise SourceFailure('active_mg_gallery_pager_unverified')
    pager, = pagers
    current = _nodes(reader, _selector('li.active'), pager)
    if len(current) != 1 or ''.join(current[0]['text']).strip() != str(page + 1):
        raise SourceFailure('active_mg_gallery_current_page_mismatch')
    next_links, last_links, numeric = [], [], set()
    for node in _nodes(reader, _selector('a[href]'), pager):
        target = _url(node, response.url)
        number, query = _page_route(target, scope)
        if query != filters or number == page:
            raise SourceFailure('active_mg_gallery_pagination_scope_changed')
        label = normalized(''.join(node['text']))
        if label.isdecimal():
            if label != str(number + 1):
                raise SourceFailure('active_mg_gallery_page_label_mismatch')
            numeric.add(number)
        if 'next' in node['attrs'].get('rel', '').split():
            next_links.append((number, target))
        if normalized(node['attrs'].get('title', '')) == 'ir para a ultima pagina':
            last_links.append(number)
    if len(last_links) > 1 or last_links and last_links[0] < max({page, *numeric}):
        raise SourceFailure('active_mg_gallery_last_page_unverified')
    last = last_links[0] if last_links else None
    if len(next_links) == 1 and next_links[0][0] == page + 1 and page + 1 in numeric:
        return next_links[0][1], last
    if not next_links and last is None and all(number < page for number in numeric):
        return None, page
    raise SourceFailure('active_mg_gallery_pagination_unverified')


def _gallery_start(fetch, url, scope, parent, reference):
    try:
        response = fetch(url, parent=parent)
    except SourceFailure as error:
        return recover_gallery(fetch, url, scope, reference, error)
    if response.url != url:
        raise SourceFailure('active_mg_gallery_entry_unverified')
    return response


def read_gallery(fetch, url, scope, parent, reference):
    """Read ordered gallery pages with an exact filter, publisher pager and unique document history."""
    result = {'pages': [], 'attachments': [], 'gaps': []}
    seen, last = set(), None
    try:
        response = _gallery_start(fetch, url, scope, parent, reference)
        page, filters = _page_route(response.url, scope)
        if page:
            raise SourceFailure('active_mg_gallery_entry_unverified')
        while True:
            reader = read_archive_html(response)
            _verify_filters(response, reader, filters)
            views = _nodes(reader, _selector(VIEW))
            if len(views) != 1:
                raise SourceFailure('active_mg_gallery_view_unverified')
            rows = gallery_rows(reader, scope, response, views[0], strict=True)
            keys = {row['url'] for row in rows}
            if not rows or len(keys) != len(rows) or seen.intersection(keys):
                raise SourceFailure('active_mg_gallery_empty_or_duplicate_documents')
            next_url, declared_last = _pager(reader, views[0], response, scope, page, filters)
            if last is not None and (declared_last is not None and declared_last != last
                                     or (next_url is None) != (page == last)):
                raise SourceFailure('active_mg_gallery_last_page_changed')
            last = last if last is not None else declared_last
            result['pages'].append({'url': response.url, 'sha256': digest(response.raw), 'page': page,
                                    'rows': len(rows), 'next_url': next_url, 'declared_last_page': declared_last})
            result['attachments'].extend(rows)
            if next_url is None:
                break
            if len(result['pages']) == MAX_GALLERY_PAGES:
                raise SourceFailure('active_mg_gallery_page_budget')
            seen.update(keys)
            url = next_url
            response = fetch(url, parent=response.url)
            if response.url != url:
                raise SourceFailure('active_mg_gallery_page_redirect')
            page += 1
    except (ValueError, OSError) as error:
        result['gaps'].append({'reason': str(error)[:240], 'url': url})
    return result
