"""Follow the Chamber's annual Diario calendar to the listed primary issues."""
from calendar import monthrange
from datetime import timedelta
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.range_archive import _navigate, _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_calendars import _caption, _one
from rebuild.listings.range_http import SourceFailure


ORIGIN = 'https://imagem.camara.leg.br'
LEGACY_PDF_HOST = 'imagem.camara.gov.br'
ENTRY = ORIGIN + '/pesquisa_diario_basica.asp'
DAY_PATH = '/dc_20b.asp'
VIEWER = '/montaPdf.asp'
PDF_PATH = '/Imagem/d/pdf/'
KIND = 'camara_journal_calendar'
MONTHS = ('Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho', 'Julho', 'Agosto', 'Setembro',
          'Outubro', 'Novembro', 'Dezembro')
DAY_CLASSES = {'calWeekDay', 'calWeekEnd', 'calWeekDaySel', 'calWeekEndSel'}


def _filters(reader):
    form = _one(reader, 'form[name=frmCima]')
    collection = _one(reader, 'select#selCodColecaoCsv', form)
    years = _one(reader, 'select#ano', form)
    option = _one(reader, 'option[value=DCD]', collection)
    if (form['attrs'].get('action') != urlsplit(ENTRY).path or form['attrs'].get('method') != 'post'
            or collection['attrs'].get('name') != 'selCodColecaoCsv' or years['attrs'].get('name') != 'ano'
            or normalized(_caption(option)) != 'diarios da camara dos deputados'
            or any(node['ambiguous_attrs'] for node in (form, collection, years, option))):
        raise SourceFailure('camara_journal_calendar_filters_unqualified')
    return option, _nodes(reader, _selector('option'), years)


def _calendar(reader, year):
    collection, years = _filters(reader)
    selected = [node for node in years if 'selected' in node['attrs']]
    table = _one(reader, 'table.table-bordered')
    headings = _nodes(reader, _selector('td.calMonthHead'), table)
    labels = [caption for node in _nodes(reader, _selector('strong'), table) if (caption := _caption(node))]
    if ('selected' not in collection['attrs'] or len(selected) != 1
            or selected[0]['ambiguous_attrs'] or selected[0]['attrs'].get('value') != str(year)
            or _caption(selected[0]) != str(year) or [_caption(node) for node in headings] != list(MONTHS)
            or labels != [str(year), *MONTHS]):
        raise SourceFailure('camara_journal_calendar_year_or_collection_mismatch')
    return {month: next(parent for parent in reversed(heading['parents']) if parent['tag'] == 'table')
            for month, heading in enumerate(headings, 1)}


def _month_days(reader, table, day):
    cells = [node for node in _nodes(reader, _selector('td'), table)
             if 'calDayHead' not in node['attrs'].get('class', '').split()
             and 'calMonthHead' not in node['attrs'].get('class', '').split()]
    count = monthrange(day.year, day.month)[1]
    first = (day.replace(day=1).weekday() + 1) % 7
    numbered = [_caption(node) for node in cells]
    if (len(cells) not in (28, 35, 42) or first + count > len(cells)
            or any(stamp != (str(offset) if 1 <= offset <= count else '')
                                               for offset, stamp in enumerate(numbered, 1 - first))):
        raise SourceFailure('camara_journal_calendar_month_incomplete')
    return cells[first + day.day - 1]


def _day_url(listing, reader, cell, day):
    klass = cell['attrs'].get('class')
    children = [node for node in reader.nodes if any(parent is cell for parent in node['parents'])]
    if klass not in DAY_CLASSES or set(cell['attrs']) != {'class'} or cell['ambiguous_attrs']:
        raise SourceFailure('camara_journal_calendar_day_unqualified')
    if not klass.endswith('Sel') and not children:
        return None
    if (not klass.endswith('Sel') or len(children) != 1 or children[0]['tag'] != 'a'
            or children[0]['attrs'].get('class') != klass.removeprefix('cal').removesuffix('Sel')):
        raise SourceFailure('camara_journal_calendar_day_unqualified')
    stamp = f'{day.day}/{day.month}/{day.year}'
    target = _url(children[0], listing)
    parts = urlsplit(target)
    if (target.partition('?')[0] != ORIGIN + DAY_PATH or set(children[0]['attrs']) != {'class', 'href'}
            or children[0]['ambiguous_attrs']
            or parse_qs(parts.query, keep_blank_values=True) != {'selCodColecaoCsv': ['D'], 'Datain': [stamp]}):
        raise SourceFailure('camara_journal_calendar_date_link_mismatch')
    return target


def _primary(response, day, *, supplement=None):
    parts = urlsplit(response.url)
    query = parse_qs(parts.query, keep_blank_values=True)
    names = query.get('narquivo', [])
    marker = '' if supplement is None else 'S' if supplement == 1 else chr(ord('A') + supplement - 2)
    digits = 5 if supplement is None else 4
    name = re.fullmatch(rf'DCD00{day:%Y%m%d}{marker}([0-9]{{{digits}}})0000[.]PDF', names[0]) if len(names) == 1 else None
    if (response.url.partition('?')[0] != ORIGIN + VIEWER or name is None
            or int(name[1]) < 1 or set(query) != {'narquivo', 'npagina'} or query['npagina'] != ['']):
        raise SourceFailure('camara_journal_viewer_identity_mismatch')
    reader = read_archive_html(response)
    redirect = _one(reader, 'meta[http-equiv]')
    refresh = re.fullmatch(r'1; URL=(.+)', redirect['attrs'].get('content', ''))
    if (redirect['ambiguous_attrs'] or redirect['attrs'].get('http-equiv', '').lower() != 'refresh' or not refresh):
        raise SourceFailure('camara_journal_pdf_link_unqualified')
    pdf = canonical_url(refresh[1], response.url)
    path = PDF_PATH + names[0]
    if pdf not in {ORIGIN + path, 'https://' + LEGACY_PDF_HOST + path}:
        raise SourceFailure('camara_journal_pdf_link_unqualified')
    number = int(name[1])
    # Normalize the archived host to the verified current path so all evidence refers to its exact 200 receipt.
    canonical_pdf = ORIGIN + path
    title = f'Diário da Câmara dos Deputados nº {number}'
    if supplement is not None:
        title += ' - Suplemento' + ('' if supplement == 1 else ' ' + marker)
    return {'id': digest(canonical_pdf.encode()), 'url': response.url, 'date': day.isoformat(),
            'title': title, 'pdf_url': canonical_pdf,
            'pdf_parent': response.url, 'pdf_final_url': canonical_pdf, 'pdf_advertised_url': pdf}


def _year_calendar(entry, year, fetch):
    _, years = _filters(read_archive_html(entry))
    available = [node for node in years if node['attrs'].get('value') == str(year)]
    if len(available) != 1 or available[0]['ambiguous_attrs'] or _caption(available[0]) != str(year):
        raise SourceFailure('camara_journal_year_not_listed')
    # The same public calendar resource accepts the displayed search fields by GET.
    url = ENTRY + '?' + urlencode({'selCodColecaoCsv': 'DCD', 'ano': year, 'blnOnChange': '0', 'enviar2': 'Pesquisar'})
    response = fetch(url, parent=entry.url)
    if response.url != url:
        raise SourceFailure('camara_journal_calendar_redirected')
    reader = read_archive_html(response)
    return response, reader, _calendar(reader, year)


def scan_camara_journal(root, window, fetch, profile):
    """Record the exact annual-calendar days and recover its linked main PDFs."""
    span = (window[1] - window[0]).days + 1
    if not 1 <= span <= 31:
        raise SourceFailure('camara_journal_requires_bounded_date_window')
    home = fetch(root)
    entry = _navigate(home, profile['navigation'], fetch)
    if entry.url != ENTRY:
        raise SourceFailure('camara_journal_entry_redirected')
    result = {'editions': [], 'publications': [], 'gaps': [], 'archive_coverage': []}
    scope, years = profile['archive_scope'], {}
    for offset in range(span):
        day = window[0] + timedelta(days=offset)
        key = {'kind': KIND, 'scope': scope, 'date': day.isoformat(), 'url': entry.url}
        stage = 'calendar'
        try:
            if day.year not in years:
                years[day.year] = _year_calendar(entry, day.year, fetch)
            listing, reader, months = years[day.year]
            key.update(url=listing.url, sha256=digest(listing.raw))
            target = _day_url(listing.url, reader, _month_days(reader, months[day.month], day), day)
            coverage = {**key, 'edition_count': int(target is not None)}
            result['archive_coverage'].append(coverage)
            if target:
                stage = 'edition_inventory'
                response = fetch(target, parent=listing.url)
                edition = _primary(response, day)
                result['editions'].append(edition)
                coverage['edition_url'] = response.url
        except (ValueError, OSError) as error:
            result['gaps'].append({**key, 'reason': str(error)[:240], 'stage': stage})
    if profile.get('camara_recruitment_index'):
        from rebuild.listings.range_camara_recruitment import scan_camara_recruitment

        try:
            scan_camara_recruitment(home, window, fetch, result)
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': root, 'kind': 'camara_recruitment_index'})
    if profile.get('camara_journal_supplements'):
        from rebuild.listings.range_camara_supplements import scan_camara_supplements

        scan_camara_supplements(window, fetch, profile, result)
    return result
