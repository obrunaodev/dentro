"""Qualify the Senate and Congress journal calendars and their official summaries."""
from calendar import monthrange
from datetime import date, datetime, timedelta
from itertools import groupby
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import urlencode, urlsplit

from rebuild.core.urls import canonical_url
from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.listings.range_archive import _navigate, _nodes, _selector, read_archive_html
from rebuild.listings.range_calendars import Scripts, _caption, _one
from rebuild.transport.http import MAX_RESPONSE, MIB, SourceFailure
from rebuild.listings.publisher_rules import SENADO_JOURNAL_PDF_LIMIT
from rebuild.native.adapter import _page_count


ENTRY_PATH = '/diarios/ver'
ARCHIVE_KIND = 'senado_journal_index'
CALENDAR = '/diarios/resources/calendario-html'
PAGES = '/diarios/BuscaPaginasDiario'
VEHICLES = {'DSF': 'senado', 'DCN': 'congresso'}
DAY_CLASS = 'sf-calendario--dia'
AVAILABLE = DAY_CLASS + '--caderno-disponivel'
SUPPLEMENT = DAY_CLASS + '--suplemento'
PENDING = DAY_CLASS + '--caderno-em-elaboracao'
SUMMARY_LIMIT = 12 * MIB
PUBLISHER_SLICE_LIMIT = 20


def _get(fetch, url, parent=None, *, limit=3 * MIB):
    response = fetch(url, parent=parent, limit=limit)
    if response.url != url:
        raise SourceFailure('senado_journal_redirected')
    if response.status != 200 or not 0 < len(response.raw) <= limit:
        raise SourceFailure('senado_journal_response_unqualified')
    return response


def _script(entry, fetch, name, declaration):
    links = [link for link in Scripts(entry.raw).links
             if re.fullmatch(rf'/diarios/js/{name}-[a-f0-9]{{32}}[.]js', link)]
    if len(links) != 1:
        raise SourceFailure('senado_journal_script_not_linked')
    script = _get(fetch, canonical_url(links[0], entry.url), entry.url)
    if any(marker not in script.raw for marker in declaration):
        raise SourceFailure('senado_journal_endpoint_not_declared')
    return script


def _filter(reader, identifier, name):
    attrs = _one(reader, f'input#{identifier}')['attrs']
    if attrs.get('name') != name or attrs.get('type') != 'radio' or not re.fullmatch(r'[1-9][0-9]*', attrs.get('value', '')):
        raise SourceFailure('senado_journal_filter_unqualified')
    return attrs['value']


def _calendar(response, month):
    reader = read_archive_html(response)
    if reader.scripts:
        raise SourceFailure('senado_journal_calendar_contains_script')
    table = _one(reader, 'table.w-100')
    body = _one(reader, 'tbody', table)
    rows = _nodes(reader, _selector('tr'), body)
    columns = [_nodes(reader, _selector('td'), row) for row in rows]
    expected_days = monthrange(*month)[1]
    sunday_offset = (date(*month, 1).weekday() + 1) % 7
    if not 4 <= len(rows) <= 6 or any(len(row) != 7 for row in columns):
        raise SourceFailure('senado_journal_calendar_shape')
    found = {}
    cells = [cell for row in columns for cell in row]
    for offset, cell in enumerate(cells, 1 - sunday_offset):
        stamp = _caption(cell)
        if ('class' in cell['ambiguous_attrs'] or DAY_CLASS not in cell['attrs'].get('class', '').split()
                or (1 <= offset <= expected_days and not stamp)
                or (not 1 <= offset <= expected_days and stamp)):
            raise SourceFailure('senado_journal_calendar_day_unqualified')
        if stamp:
            found[offset] = (reader, cell)
    if len(found) != expected_days:
        raise SourceFailure('senado_journal_calendar_incomplete')
    return found


def _day_primary(reader, cell, nominal_day):
    stamp = str(nominal_day.day)
    classes = set(cell['attrs']['class'].split())
    children = [node for node in reader.nodes if any(parent is cell for parent in node['parents'])]
    if (classes == {DAY_CLASS} and _caption(cell) == stamp and not children
            and set(cell['attrs']) == {'class'} and not cell['ambiguous_attrs']):
        return None, False
    if (classes == {DAY_CLASS, PENDING} and set(cell['attrs']) == {'class'} and not cell['ambiguous_attrs']
            and _caption(cell) == stamp and len(children) == 1 and children[0]['tag'] == 'div'
            and not children[0]['attrs'] and not children[0]['ambiguous_attrs'] and _caption(children[0]) == stamp):
        raise SourceFailure('senado_journal_edition_in_preparation')
    anchors = [node for node in children if node['tag'] == 'a']
    if (not {DAY_CLASS, AVAILABLE} <= classes <= {DAY_CLASS, AVAILABLE, SUPPLEMENT}
            or _caption(cell) != stamp or len(anchors) != 1 or _caption(anchors[0]) != stamp):
        raise SourceFailure('senado_journal_day_inventory_unqualified')
    anchor = anchors[0]
    if 'href' in anchor['ambiguous_attrs']:
        raise SourceFailure('senado_journal_edition_link_ambiguous')
    # The reviewed calendar exposes exactly one anchor, optionally wrapped in a plain div.
    wrappers = [node for node in children if node is not anchor]
    if (set(cell['attrs']) != {'class'} or cell['ambiguous_attrs'] or anchor['ambiguous_attrs']
            or set(anchor['attrs']) != {'href'} or len(wrappers) > 1
            or any(node['tag'] != 'div' or node['attrs'] or node['ambiguous_attrs']
                   or not any(parent is node for parent in anchor['parents']) for node in wrappers)):
        raise SourceFailure('senado_journal_calendar_secondary_affordance')
    target = re.fullmatch(rf'{ENTRY_PATH}/([1-9][0-9]{{0,8}})', anchor['attrs']['href'])
    if target is None:
        raise SourceFailure('senado_journal_edition_link_unqualified')
    return int(target[1]), SUPPLEMENT in classes


def _edition_metadata(response, identity, nominal_day, vehicle, primary=None):
    scripts = re.findall(rb'(?m)^\s*var diario = (\{[^\r\n]*\});\s*$', response.raw)
    if len(scripts) != 1:
        raise SourceFailure('senado_journal_metadata_missing')
    data = decode(scripts[0])
    caderno, pagination = data.get('caderno'), data.get('paginacao')
    if not isinstance(caderno, dict) or not isinstance(pagination, dict):
        raise SourceFailure('senado_journal_metadata_unqualified')
    if (type(caderno.get('codigo')) is not int or caderno['codigo'] != identity or caderno.get('sglVeiculo') != vehicle
            or caderno.get('dataDiario') != f'{nominal_day.isoformat()}T00:00:00'
            or type(data.get('ano')) is not int or data['ano'] != nominal_day.year
            or caderno.get('emElaboracao') is not False or 'codigoCadernoPrincipal' not in data
            or data.get('codigoCadernoPrincipal') != (primary['id'] if primary else None)
            or primary and type(data['codigoCadernoPrincipal']) is not int
            or caderno.get('classe') != ('Suplemento' if primary else 'CadernoPrincipal')):
        raise SourceFailure('senado_journal_edition_identity_mismatch')
    return caderno, pagination, data


def _edition_record(response, caderno, pagination, data, primary):
    number, total, size = (caderno.get(key) for key in ('numero', 'qtdPaginas', 'qtdBytesArquivo'))
    first, last, limit = (pagination.get(key) for key in (
        'sequenciaSumarioInicio', 'sequenciaSumarioFim', 'limitePaginasDownload'))
    label, timestamp = data.get('tituloLongo'), caderno.get('dataPublicacao')
    if (any(type(value) is not int or value < 1 for value in (number, total, size, first, last, limit))
            or not first <= last <= total or limit != PUBLISHER_SLICE_LIMIT or last - first + 1 > limit
            or pagination.get('quantidadePaginas') != total or caderno.get('paginaSumarioInicio') != first
            or caderno.get('paginaSumarioFim') != last or primary and primary['number'] != number
            or not isinstance(label, str) or not label.strip() or not isinstance(timestamp, str)):
        raise SourceFailure('senado_journal_pagination_or_label_mismatch')
    if 'T' not in timestamp:
        raise SourceFailure('senado_journal_publication_timestamp_unqualified')
    datetime.fromisoformat(timestamp)
    reader = read_archive_html(response)
    controls = [node['attrs'] for node in _nodes(reader, _selector('button[aria-label]'))
                if node['attrs']['aria-label'] == 'Sumário']
    day = _caption(_one(reader, 'span#dataPublicacao'))
    if (len(controls) != 1 or controls[0].get('data-sequencia-pagina') != str(first)
            or controls[0].get('data-sequencia-pagina-final') != str(last)
            or day != date.fromisoformat(caderno['dataDiario'][:10]).strftime('%d/%m/%Y')):
        raise SourceFailure('senado_journal_viewer_identity_mismatch')
    return {'id': caderno['codigo'], 'journal': caderno['sglVeiculo'], 'number': number,
            'nominal_date': caderno['dataDiario'][:10], 'source_publication_timestamp': timestamp, 'title': label,
            'url': response.url, 'sha256': digest(response.raw), 'primary_id': data['codigoCadernoPrincipal'],
            'edition_bytes': size, 'edition_pages': total, 'summary_first_page': first, 'summary_last_page': last,
            'publisher_slice_limit': limit, 'full_pdf_url': _full_pdf_link(reader, response.url, caderno['codigo'])}


def _full_pdf_link(reader, parent, identity):
    modal = _nodes(reader, _selector('div#modalDownload'))
    if len(modal) != 1:
        return None
    expected = f'{PAGES}?codDiario={identity}&download=true'
    controls = [node for node in _nodes(reader, _selector('a'), modal[0])
                if _caption(node).startswith('Diário completo (')]
    if (len(controls) != 1 or 'href' in controls[0]['ambiguous_attrs']
            or controls[0]['attrs'].get('href') != expected):
        return None
    return canonical_url(expected, parent)


def _supplement_ids(response, data):
    rows = data.get('suplementos')
    if not isinstance(rows, list) or len(rows) > 20:
        raise SourceFailure('senado_journal_supplements_unqualified')
    identifiers = [item.get('codigo') if isinstance(item, dict) else None for item in rows]
    if any(type(code) is not int or not 1 <= code <= 999999999 for code in identifiers):
        raise SourceFailure('senado_journal_supplement_identity_invalid')
    reader = read_archive_html(response)
    menus = _nodes(reader, _selector('div.dropdown-menu[aria-labelledby=dropdownMenu1]'))
    links = _nodes(reader, _selector('a.dropdown-item'), menus[0]) if len(menus) == 1 else []
    expected_links = {f'{ENTRY_PATH}/{code}' for code in identifiers}
    if any('href' in node['ambiguous_attrs'] for node in links):
        raise SourceFailure('senado_journal_supplement_link_ambiguous')
    if (len(menus) > 1 or len(links) != len(expected_links) or len(identifiers) != len(expected_links)
            or {node['attrs'].get('href') for node in links} != expected_links):
        raise SourceFailure('senado_journal_supplement_links_mismatch')
    return identifiers


def _day_editions(fetch, response, day, vehicle, cell):
    identity, has_supplement = _day_primary(*cell, day)
    if identity is None:
        return []
    primary_url = canonical_url(f'{ENTRY_PATH}/{identity}', response.url)
    primary_response = _get(fetch, primary_url, response.url)
    caderno, pagination, data = _edition_metadata(primary_response, identity, day, vehicle)
    primary = _edition_record(primary_response, caderno, pagination, data, None)
    supplements = _supplement_ids(primary_response, data)
    if bool(supplements) != has_supplement or identity in supplements:
        raise SourceFailure('senado_journal_calendar_supplements_mismatch')
    editions = [primary]
    for code in supplements:
        url = canonical_url(f'{ENTRY_PATH}/{code}', primary_response.url)
        supplement = _get(fetch, url, primary_response.url)
        parts = _edition_metadata(supplement, code, day, vehicle, primary)
        editions.append(_edition_record(supplement, *parts, primary))
    return editions


def _summary(fetch, edition, page_count, deadline):
    first, last = edition['summary_first_page'], edition['summary_last_page']
    parameters = {'codDiario': edition['id'], 'seqPaginaInicial': first}
    if first != last:
        # The browser viewer drops an end equal to the edition's final page.
        if last == edition['edition_pages']:
            raise SourceFailure('senado_journal_summary_overlaps_final_page')
        parameters['seqPaginaFinal'] = last
    url = canonical_url(PAGES + '?' + urlencode(parameters), edition['url'])
    response = _get(fetch, url, edition['url'], limit=SUMMARY_LIMIT)
    if (response.headers.get('content-type', '').partition(';')[0] != 'application/pdf'
            or not response.raw.startswith(b'%PDF-') or b'%%EOF' not in response.raw[-1024:]):
        raise SourceFailure('senado_journal_summary_not_pdf')
    if page_count is None:
        raise SourceFailure('senado_journal_pdfinfo_unavailable')
    with tempfile.NamedTemporaryFile(suffix='.pdf') as document:
        document.write(response.raw)
        document.flush()
        pages = _page_count(Path(document.name), page_count, deadline)
    if pages != last - first + 1:
        raise SourceFailure('senado_journal_summary_page_count_mismatch')
    return {'url': url, 'sha256': digest(response.raw), 'bytes': len(response.raw), 'pages': pages}


def _scan_month(group, fetch, calendar_script, publication, value, vehicle, deadline, result):
    month, days = group
    params = {'mes': month[1], 'ano': month[0], 'veiculo': value, 'tipo': publication}
    url = canonical_url(CALENDAR + '?' + urlencode(params), calendar_script.url)
    try:
        response = _get(fetch, url, calendar_script.url)
        cells = _calendar(response, month)
    except (ValueError, OSError) as error:
        result['gaps'].extend({'journal': vehicle, 'nominal_date': day.isoformat(), 'calendar_url': url,
                               'reason': str(error)[:240], 'stage': 'calendar'} for day in days)
        return
    body_hash = digest(response.raw)
    page_count = shutil.which('pdfinfo')
    for day in days:
        key = {'journal': vehicle, 'nominal_date': day.isoformat(), 'calendar_url': url,
               'calendar_sha256': body_hash}
        try:
            editions = _day_editions(fetch, response, day, vehicle, cells[day.day])
        except (ValueError, OSError) as error:
            stage = 'publication_pending' if str(error) == 'senado_journal_edition_in_preparation' else 'edition_inventory'
            result['gaps'].append({**key, 'reason': str(error)[:240], 'stage': stage})
            continue
        result['days'].append({**key, 'edition_ids': [entry['id'] for entry in editions]})
        for edition in editions:
            try:
                edition['summary'] = _summary(fetch, edition, page_count, deadline)
            except (ValueError, OSError) as error:
                result['gaps'].append({**key, 'edition_id': edition['id'], 'reason': str(error)[:240], 'stage': 'summary'})
            result['editions'].append(edition)


def _check_window(window, fetch, deadline):
    if (not isinstance(window, (tuple, list)) or len(window) != 2 or any(type(day) is not date for day in window)
            or not 0 <= (window[1] - window[0]).days < 31 or not callable(fetch)
            or type(deadline) not in (float, int)):
        raise ValueError('senado_journal_requires_bounded_date_window')


def _index(entry, window, fetch, deadline):
    route = urlsplit(entry.url)
    if route.path != ENTRY_PATH or route.query:
        raise SourceFailure('senado_journal_root_unqualified')
    calendar_script = _script(entry, fetch, 'calendario-controller',
                              ((CALENDAR + '?mes=').encode(), b'&ano=', b'&veiculo=', b'&tipo='))
    _script(entry, fetch, 'pdf-viewer-facade', ((PAGES + '?codDiario=').encode(), b'&seqPaginaInicial=', b'&seqPaginaFinal='))
    reader = read_archive_html(entry)
    publication = _filter(reader, 'option_calendario_data_publicacao', 'option_calendario_data')
    values = {key: _filter(reader, 'option_calendario_veiculo_' + radio, 'option_calendario_veiculo')
              for key, radio in VEHICLES.items()}
    if len(set(values.values())) != len(VEHICLES):
        raise SourceFailure('senado_journal_vehicle_filters_ambiguous')
    result = {'days': [], 'editions': [], 'gaps': []}
    days = [window[0] + timedelta(days=offset) for offset in range((window[1] - window[0]).days + 1)]
    for vehicle, value in values.items():
        for month, group in groupby(days, key=lambda day: (day.year, day.month)):
            _scan_month((month, group), fetch, calendar_script, publication, value, vehicle, deadline, result)
    return result


def read_senado_journal_index(root, window, fetch, deadline):
    """Inventory nominal issue dates and retain tables of contents from a qualified archive root."""
    _check_window(window, fetch, deadline)
    root = canonical_url(root)
    route = urlsplit(root)
    if route.path != ENTRY_PATH or route.query:
        raise SourceFailure('senado_journal_root_unqualified')
    return _index(_get(fetch, root), window, fetch, deadline)


def scan_senado_journal_archive(root, window, fetch, profile, deadline):
    """Follow official journal links and expose in-budget full PDFs for native screening."""
    _check_window(window, fetch, deadline)
    if not isinstance(profile, dict):
        raise SourceFailure('senado_journal_navigation_unqualified')
    navigation, scope = profile.get('navigation'), profile.get('archive_scope')
    if (not isinstance(navigation, list) or not 1 <= len(navigation) <= 6
            or any(canonical_url(url) != url for url in navigation)
            or not isinstance(scope, str) or not scope.strip()):
        raise SourceFailure('senado_journal_navigation_unqualified')
    entry = _navigate(fetch(root), navigation, fetch)
    if entry.url != navigation[-1]:
        raise SourceFailure('senado_journal_entry_redirected')
    result = _index(entry, window, fetch, deadline)
    coverage = {'kind': ARCHIVE_KIND, 'scope': scope, 'url': entry.url, 'days': result['days'],
                'listing_urls': sorted({day['calendar_url'] for day in result['days']}),
                'editions': result['editions']}
    gaps = [{**gap, 'kind': ARCHIVE_KIND, 'scope': scope, 'url': gap['calendar_url']}
            for gap in result['gaps']]
    editions = []
    for edition in result['editions']:
        pdf_url = edition['full_pdf_url']
        maximum = SENADO_JOURNAL_PDF_LIMIT if urlsplit(edition['url']).hostname == 'legis.senado.leg.br' else MAX_RESPONSE
        if pdf_url and edition['edition_bytes'] <= maximum:
            download = {'id': digest(pdf_url.encode()), 'url': edition['url'], 'date': edition['nominal_date'],
                        'title': edition['title'], 'pdf_url': pdf_url, 'pdf_parent': edition['url'], 'pdf_final_url': pdf_url,
                        'pdf_expected_pages': edition['edition_pages'], 'pdf_size': edition['edition_bytes']}
            if edition['edition_bytes'] > MAX_RESPONSE:
                download['pdf_limit'] = edition['edition_bytes']
            editions.append(download)
            continue
        reason = ('senado_journal_edition_exceeds_response_limit' if pdf_url
                  else 'senado_journal_edition_content_unscanned')
        gaps.append({'kind': ARCHIVE_KIND, 'scope': scope, 'stage': 'edition_body', 'reason': reason,
                     'url': edition['url'], 'journal': edition['journal'], 'nominal_date': edition['nominal_date'],
                     'edition_id': edition['id']})
    return {'editions': editions, 'publications': [], 'archive_coverage': [coverage], 'gaps': gaps}
