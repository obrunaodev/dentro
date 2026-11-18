"""Recover legacy SEPLAG search links through the publisher's current form."""
import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.listings.range_archive import _nodes, _selector, read_archive_html
from rebuild.listings.range_http import SourceFailure


FIELDS = {'texto', 'shs_term_node_tid_depth', 'field_tags_tid', 'data_filter[min]', 'data_filter[max]'}
TAG_SUFFIX = r' \([1-9]\d{0,9}\)'


def _form(response):
    target = urlsplit(response.url).path
    reader = read_archive_html(response)
    forms = [node for node in _nodes(reader, _selector('form'))
             if node['attrs'].get('action') == target and node['attrs'].get('method') == 'get']
    if len(forms) != 1:
        raise SourceFailure('active_mg_search_form_unverified')
    fields = _nodes(reader, _selector('input[name]'), forms[0]) + _nodes(reader, _selector('select[name]'), forms[0])
    tags = [node['attrs'] for node in fields if node['attrs']['name'] == 'field_tags_tid']
    if not FIELDS <= {node['attrs']['name'] for node in fields} or len(tags) != 1:
        raise SourceFailure('active_mg_search_form_unverified')
    return tags[0]


def recover_gallery(fetch, url, scope, reference, error):
    """Retry an obsolete date-field spelling with the exact term chosen by the public form."""
    if str(error) != 'http_500' or reference is None:
        raise error
    legacy = parse_qs(urlsplit(url).query, keep_blank_values=True)
    old_fields = FIELDS - {'data_filter[min]', 'data_filter[max]'} | {
        'data_filter[min][date]', 'data_filter[max][date]'}
    if (set(legacy) != old_fields or any(len(values) != 1 for values in legacy.values())
            or any(legacy[name] != [''] for name in ('texto', 'data_filter[min][date]', 'data_filter[max][date]'))
            or legacy['shs_term_node_tid_depth'] != ['All']):
        raise error
    term, = legacy['field_tags_tid']
    if not 1 <= len(term) <= 128 or re.search(TAG_SUFFIX + r'$', term):
        raise error
    autocomplete = _form(reference).get('data-autocomplete-path', '')
    route = urlsplit(scope)
    if not re.fullmatch(re.escape(route.path) + r'/entity_reference_autocomplete/taxonomy_term/default/[A-Za-z0-9_-]{32,64}', autocomplete):
        raise SourceFailure('active_mg_search_autocomplete_unverified')
    suggest = scope.removesuffix(route.path) + autocomplete + '?' + urlencode({'q': term})
    response = fetch(suggest, parent=reference.url, limit=64 * 1024)
    if response.url != suggest or response.status != 200:
        raise SourceFailure('active_mg_search_autocomplete_unverified')
    rows = json.loads(response.raw)
    if not isinstance(rows, list) or len(rows) > 25:
        raise SourceFailure('active_mg_search_autocomplete_unverified')
    exact = [row['value'] for row in rows if isinstance(row, dict) and isinstance(row.get('label'), str)
             and isinstance(row.get('value'), str) and normalized(row['label']) == normalized(term)
             and re.fullmatch(re.escape(row['label']) + TAG_SUFFIX, row['value'])]
    if len(exact) != 1:
        raise SourceFailure('active_mg_search_term_unverified')
    query = urlencode({'texto': '', 'shs_term_node_tid_depth': 'All', 'field_tags_tid': exact[0],
                       'data_filter[min]': '', 'data_filter[max]': ''})
    target = url.partition('?')[0] + '?' + query
    recovered = fetch(target, parent=response.url)
    if recovered.url != target or recovered.status != 200 or _form(recovered).get('value') != exact[0]:
        raise SourceFailure('active_mg_search_result_scope_unverified')
    return recovered
