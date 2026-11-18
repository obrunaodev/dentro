"""Independently bind DCD calendar claims and PDFs to retained Câmara bytes."""
from calendar import Calendar, SUNDAY
from datetime import date
import re
from urllib.parse import parse_qs, urlsplit

from range_receipt import digest, require
from range_supplement_receipt import _Markup, _advertises, _linked_url, _receipt


KIND = 'camara_journal_calendar'
ORIGIN = 'https://imagem.camara.leg.br'
LIBRARY = 'https://www.camara.leg.br/biblioteca-e-publicacoes/'
INDEX = ORIGIN + '/diarios.asp?selCodColecaoCsv=D'
CALENDAR = ORIGIN + '/pesquisa_diario_basica.asp'
VIEWER = ORIGIN + '/montaPdf.asp'
MONTHS = 'Janeiro Fevereiro Março Abril Maio Junho Julho Agosto Setembro Outubro Novembro Dezembro'.split()


def _marked_day(raw, day, listing):
    markup = _Markup(raw)
    years = markup.one('select', id='ano')
    collection = markup.one('select', id='selCodColecaoCsv')
    expected = [(years, str(day.year)), (collection, 'DCD')]
    for field, value in expected:
        selected = [node for node in markup.find('option', inside=field) if 'selected' in markup.tags[node][1]]
        require(len(selected) == 1 and markup.attr(selected[0], 'value') == value,
                'DCD selected calendar year or collection differs')
    headings = markup.find('td', **{'class': 'calMonthHead'})
    require([markup.text(node) for node in headings] == MONTHS, 'DCD calendar lacks its exact annual month sequence')
    ancestors = markup.tags[headings[day.month - 1]][3]
    table = next(index for index in reversed(ancestors) if markup.tags[index][0] == 'table')
    grid = [node for node in markup.find('td', inside=table)
            if markup.attr(node, 'class') not in ('calMonthHead', 'calDayHead')]
    dates = list(Calendar(SUNDAY).itermonthdays(day.year, day.month))
    require(len(grid) >= len(dates) and len(grid) <= 42 and len(grid) % 7 == 0
            and [markup.text(node) for node in grid] == [str(number or '') for number in dates] + [''] * (len(grid) - len(dates)),
            'DCD month grid differs from the official calendar date')
    cell = grid[dates.index(day.day)]
    nodes = markup.find(inside=cell)
    css = markup.attr(cell, 'class')
    require(set(markup.tags[cell][1]) == {'class'} and not markup.tags[cell][4], 'DCD day cell attributes differ')
    if css in ('calWeekDay', 'calWeekEnd') and not nodes:
        return None
    target = f'{ORIGIN}/dc_20b.asp?selCodColecaoCsv=D&Datain={day.day}/{day.month}/{day.year}'
    require(css in ('calWeekDaySel', 'calWeekEndSel') and len(nodes) == 1 and markup.tags[nodes[0]][0] == 'a'
            and set(markup.tags[nodes[0]][1]) == {'href', 'class'} and not markup.tags[nodes[0]][4]
            and markup.attr(nodes[0], 'class') == css[3:-3]
            and _linked_url(markup.attr(nodes[0], 'href'), listing) == target,
            'DCD listed date does not have its exact published link')
    return target


def verify_camara_calendar(coverage, result, receipts, bodies):
    """Verify an annual calendar's exact dated link and chain from the publisher."""
    root, listing = result['root_url'], coverage['url']
    day = date.fromisoformat(coverage['date'])
    require(listing.partition('?')[0] == CALENDAR and parse_qs(urlsplit(listing).query, keep_blank_values=True) == {
        'selCodColecaoCsv': ['DCD'], 'ano': [str(day.year)], 'blnOnChange': ['0'], 'enviar2': ['Pesquisar']},
        'DCD calendar URL differs from its reviewed year filters')
    require(receipts.get(listing) == (CALENDAR, coverage['sha256']), 'DCD annual calendar lacks retained evidence')
    parent, raw = root, bodies.read(receipts[root][1])
    for child in (LIBRARY, INDEX, CALENDAR):
        require(_advertises(raw, parent, 'a', 'href', child), 'DCD official calendar navigation link absent')
        raw = _receipt(child, parent, receipts, bodies)
        parent = child
    target = _marked_day(bodies.read(coverage['sha256']), day, listing)
    require(type(coverage['edition_count']) is int and coverage['edition_count'] == int(target is not None),
            'DCD primary edition count differs from the official date cell')
    edition = coverage.get('edition_url')
    if edition:
        require(target and target == receipts.get(edition, (None,))[0]
                and any(row['url'] == target and row['parent'] == listing and row['status'] in (301, 302, 303, 307, 308)
                        for row in result['requests']), 'DCD viewer has no exact calendar redirect')
    elif target:
        require(any(gap.get('kind') == KIND and gap.get('date') == coverage['date'] for gap in result['gaps']),
                'DCD marked date has no verified viewer or source gap')
    return edition


def verify_camara_edition(edition, receipts, bodies):
    """Bind the exact issue date, advertised alias and canonical PDF URL to its viewer."""
    viewer, pdf = edition['url'], edition['pdf_url']
    day = date.fromisoformat(edition['date'])
    query = parse_qs(urlsplit(viewer).query, keep_blank_values=True)
    filenames = query.get('narquivo', [])
    name = re.fullmatch(rf'DCD00{day:%Y%m%d}(\d{{5}})0000\.PDF', filenames[0]) if len(filenames) == 1 else None
    require(viewer.partition('?')[0] == VIEWER and name and int(name[1]) > 0
            and set(query) == {'narquivo', 'npagina'} and query['npagina'] == [''],
            'DCD viewer does not identify this exact issue date')
    raw = bodies.read(receipts[viewer][1])
    markup = _Markup(raw)
    tags = [tag for tag in markup.find('meta') if (markup.attr(tag, 'http-equiv') or '').lower() == 'refresh']
    require(len(tags) == 1, 'DCD viewer has missing or ambiguous refresh destinations')
    target = re.fullmatch(r'1; URL=(.+)', markup.attr(tags[0], 'content') or '')
    path = '/Imagem/d/pdf/' + filenames[0]
    link = urlsplit(target[1]) if target else None
    require(link and link.scheme in ('http', 'https') and link.netloc.lower() == link.hostname
            and link.path == path and not link.query, 'DCD viewer refresh destination does not match the issue')
    advertised = f'https://{link.hostname}{link.path}'
    require(advertised in (ORIGIN + path, 'https://imagem.camara.gov.br' + path)
            and edition['pdf_advertised_url'] == advertised and edition['pdf_parent'] == viewer
            and pdf == edition['pdf_final_url'] == ORIGIN + path and edition['id'] == digest(pdf.encode())
            and edition['title'] == f'Diário da Câmara dos Deputados nº {int(name[1])}'
            and (pdf not in receipts or receipts[pdf][0] == viewer), 'DCD PDF does not match the retained viewer')
