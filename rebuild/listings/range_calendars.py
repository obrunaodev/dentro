"""Read official bulletin calendars and retain their exact daily inventory."""
from calendar import monthrange
from datetime import date, timedelta
from html.parser import HTMLParser
import re
from urllib.parse import urlencode, urlsplit

from rebuild.core.urls import canonical_url
from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.listings.range_archive import _navigate, _nodes, _selector, read_archive_html
from rebuild.listings.range_http import SourceFailure


class Scripts(HTMLParser):
    """Find the public scripts declared by a calendar entry page."""

    def __init__(self, raw):
        super().__init__()
        self.links = set()
        self.feed(raw.decode('utf-8'))
        self.close()

    def handle_starttag(self, tag, attrs):
        values = [value for key, value in attrs if key == 'src']
        if tag == 'script' and len(values) == 1 and values[0]:
            self.links.add(values[0])


def _endpoint(response, path, parameters):
    if not isinstance(path, str) or not re.fullmatch(r'/[A-Za-z0-9_/-]+', path):
        raise SourceFailure('invalid_calendar_endpoint')
    return canonical_url(path + '?' + urlencode(parameters), response.url)


def _edition(day, listing, target, caption, pages=None):
    pdf = canonical_url(target, listing)
    parts = urlsplit(pdf)
    if (parts.hostname != urlsplit(listing).hostname or not parts.path.lower().endswith('.pdf')
            or parts.query or pdf == listing):
        raise SourceFailure('unqualified_calendar_attachment')
    return _edition_record(day, listing, pdf, caption, pages)


def _edition_record(day, listing, pdf, caption, pages=None):
    return {'id': digest(pdf.encode()), 'url': listing, 'date': day.isoformat(), 'title': caption,
            'pdf_url': pdf, 'pdf_parent': listing, 'pdf_expected_pages': pages}


def _daily_index(response, day):
    data = decode(response.raw)
    rows = data.get('resultado') if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) > 100:
        raise SourceFailure('unqualified_daily_bulletin_index')
    editions = {}
    for row in rows:
        if (not isinstance(row, dict) or row.get('data') != day.isoformat()
                or row.get('pagina') != 1 or type(row.get('totalPaginas')) is not int
                or not 1 <= row['totalPaginas'] <= 2000 or not isinstance(row.get('tipo'), str)
                or not row['tipo'] or not isinstance(row.get('url'), str)):
            raise SourceFailure('unqualified_daily_bulletin_row')
        edition = _edition(day, response.url, row['url'], row['tipo'][:100], row['totalPaginas'])
        if edition['id'] in editions:
            raise SourceFailure('duplicate_daily_bulletin_document')
        editions[edition['id']] = edition
    # The source reports all indexed PDF pages but returns one first-page row per document.
    if type(data.get('quantidadeTotal')) is not int or data['quantidadeTotal'] != sum(
            entry['pdf_expected_pages'] for entry in editions.values()):
        raise SourceFailure('incomplete_daily_bulletin_index')
    return list(editions.values())


def _daily_response(entry, day, fetch, profile):
    script = profile['script']
    if script not in Scripts(entry.raw).links:
        raise SourceFailure('calendar_script_not_linked')
    source = fetch(canonical_url(script, entry.url), parent=entry.url)
    path = profile['index_path']
    if (path + '?diaSelecionado=') not in source.raw.decode('utf-8'):
        raise SourceFailure('calendar_index_not_declared')
    url = _endpoint(entry, path, {'diaSelecionado': day.isoformat()})
    response = fetch(url, parent=source.url, headers={'Accept': 'application/json'})
    if response.url != url:
        raise SourceFailure('calendar_index_redirected')
    return response


def _caption(node):
    return ' '.join(' '.join(node['text']).split())


def _one(reader, selector, parent=None):
    children = _nodes(reader, _selector(selector), parent)
    if len(children) != 1:
        raise SourceFailure('ambiguous_edition_calendar_structure')
    return children[0]


def _neighbor(month, offset):
    ordinal = month.year * 12 + month.month - 1 + offset
    year, zero_month = divmod(ordinal, 12)
    return f'BuscaCalendario({zero_month + 1}, {year});'


def _month_cells(response, month):
    reader = read_archive_html(response)
    table = _one(reader, 'table.tabela_calendario')
    prior = _one(reader, 'input.btn_proximo')['attrs'].get('onclick')
    following = _nodes(reader, _selector('input.btn_anterior'))
    if (prior != _neighbor(month, -1) or len(following) > 1
            or following and following[0]['attrs'].get('onclick') != _neighbor(month, 1)):
        raise SourceFailure('edition_calendar_month_mismatch')
    cells = {}
    for node in _nodes(reader, _selector('td'), table):
        stamp = _caption(node)
        if not stamp:
            continue
        if not re.fullmatch(r'[0-9]{1,2}', stamp) or int(stamp) in cells:
            raise SourceFailure('ambiguous_edition_calendar_day')
        cells[int(stamp)] = (reader, node)
    if set(cells) != set(range(1, monthrange(month.year, month.month)[1] + 1)):
        raise SourceFailure('incomplete_edition_calendar_month')
    return cells


def _calendar_edition(day, url, anchor, caption):
    call = anchor['attrs'].get('onclick', '')
    target = re.fullmatch(r"AbreDiario\('([^']+)'\);?", call)
    if target is None:
        raise SourceFailure('edition_calendar_attachment_missing')
    return _edition(day, url, target.group(1), caption)


def _day_cell(day, response, group, fetch, profile):
    reader, node = group
    if _nodes(reader, _selector('div.data_vazia'), node):
        if _nodes(reader, _selector('a'), node):
            raise SourceFailure('edition_calendar_empty_contradiction')
        return response, []
    if 'diario_unico' in node['attrs'].get('class', '').split():
        anchor = _one(reader, 'a[onclick]', node)
        return response, [_calendar_edition(day, response.url, anchor, 'Edição principal')]
    call = re.fullmatch(r"BuscaDiarios\(\s*'([0-9]+)'\s*,\s*'([0-9]+)'\s*,\s*'([0-9]+)'\s*\);?",
                        node['attrs'].get('onclick', ''))
    if call is None or tuple(map(int, call.groups())) != (day.day, day.month, day.year):
        raise SourceFailure('edition_calendar_day_link_unqualified')
    url = _endpoint(response, profile['day_path'], {'dia': day.day, 'mes': day.month, 'ano': day.year})
    listing = fetch(url, parent=response.url)
    rows = _nodes(read_archive_html(listing), _selector('a.lista_diario'))
    if len(rows) < 2 or listing.url != url:
        raise SourceFailure('edition_calendar_day_inventory_incomplete')
    editions = [_calendar_edition(day, url, row, _caption(row)) for row in rows]
    if len(editions) != len({edition['id'] for edition in editions}):
        raise SourceFailure('duplicate_calendar_edition_document')
    return listing, editions


def _month_response(entry, month, fetch, profile):
    text = entry.raw.decode('utf-8')
    if any(path.removeprefix('/') not in text for path in (profile['index_path'], profile['day_path'])):
        raise SourceFailure('edition_calendar_endpoints_not_declared')
    url = _endpoint(entry, profile['index_path'], {'mes': month.month, 'ano': month.year})
    listing = fetch(url, parent=entry.url)
    if listing.url != url:
        raise SourceFailure('edition_calendar_month_redirected')
    return listing, _month_cells(listing, month)


def scan_exact_days(window, fetch, parent, scope, day_url, parse_editions, *, kind):
    """Record each explicitly returned daily inventory or its source failure."""
    span = (window[1] - window[0]).days + 1
    if not 1 <= span <= 31:
        raise SourceFailure('edition_calendar_requires_window_of_at_most_31_days')
    result = {'editions': [], 'publications': [], 'gaps': [], 'archive_coverage': []}
    for offset in range(span):
        day = window[0] + timedelta(days=offset)
        url = day_url(day)
        try:
            response = fetch(url, parent=parent)
            if response.url != url:
                raise SourceFailure('daily_bulletin_index_redirected')
            editions = parse_editions(response, day)
            if len(editions) != len({edition['id'] for edition in editions}):
                raise SourceFailure('duplicate_daily_bulletin_document')
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'date': day.isoformat(), 'url': url,
                                   'scope': scope, 'kind': kind})
            continue
        result['editions'].extend(editions)
        result['archive_coverage'].append({'kind': kind, 'scope': scope, 'date': day.isoformat(), 'url': response.url,
                                           'sha256': digest(response.raw), 'edition_count': len(editions)})
    return result


def scan_calendar(root, window, fetch, profile):
    """Inventory dated official bulletin documents and flag every unproved day."""
    span = (window[1] - window[0]).days + 1
    if not 1 <= span <= 31:
        raise SourceFailure('edition_calendar_requires_window_of_at_most_31_days')
    entry = _navigate(fetch(root), profile['navigation'], fetch)
    result = {'editions': [], 'publications': [], 'gaps': [], 'archive_coverage': []}
    monthly = profile['protocol'] == 'edition-month-calendar'
    month, listing, cells, month_error = None, None, None, None
    for offset in range(span):
        day = window[0] + timedelta(days=offset)
        if monthly and month != day.replace(day=1):
            month, month_error = day.replace(day=1), None
            try:
                listing, cells = _month_response(entry, month, fetch, profile)
            except (ValueError, OSError) as error:
                # A shared failed month still leaves one explicit gap per requested date.
                month_error = str(error)
        try:
            if monthly:
                if month_error is not None:
                    raise SourceFailure(month_error)
                response, editions = _day_cell(day, listing, cells[day.day], fetch, profile)
            else:
                response = _daily_response(entry, day, fetch, profile)
                editions = _daily_index(response, day)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'date': day.isoformat(), 'url': entry.url})
            continue
        result['editions'].extend(editions)
        result['archive_coverage'].append({'scope': profile['archive_scope'], 'date': day.isoformat(),
                                           'url': response.url, 'sha256': digest(response.raw),
                                           'edition_count': len(editions)})
    return result
