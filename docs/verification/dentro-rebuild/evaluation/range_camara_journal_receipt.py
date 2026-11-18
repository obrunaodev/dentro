"""Independently bind DCD calendar claims and PDFs to retained Câmara bytes."""
from calendar import Calendar, SUNDAY
from datetime import date
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from range_receipt import digest, require
from range_supplement_receipt import _Markup, _advertises, _linked_url, _receipt


KIND = 'camara_journal_calendar'
SUPPLEMENTS = 'camara_journal_supplement_inventory'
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
    parent = urlsplit(receipts[viewer][0])
    volume = parse_qs(parent.query).get('txSuplemento')
    if volume is not None:
        number, = volume
        require(number.isdecimal() and 1 <= int(number) <= 26 and parent.scheme == 'https'
                and parent.netloc == 'imagem.camara.leg.br' and parent.path == '/dc_20b.asp'
                and parse_qs(parent.query) == {'selCodColecaoCsv': ['D'], 'Datain': [f'{day.day}/{day.month}/{day.year}'],
                                               'txSuplemento': volume},
                'Unqualified supplemental DCD request')
    marker = '' if volume is None else 'S' if int(number) == 1 else chr(ord('A') + int(number) - 2)
    digits = 5 if volume is None else 4
    name = re.fullmatch(rf'DCD00{day:%Y%m%d}{marker}(\d{{{digits}}})0000\.PDF', filenames[0]) if len(filenames) == 1 else None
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
    title = f'Diário da Câmara dos Deputados nº {int(name[1])}'
    if volume is not None:
        title += ' - Suplemento' + ('' if marker == 'S' and int(number) == 1 else ' ' + marker)
    require(advertised in (ORIGIN + path, 'https://imagem.camara.gov.br' + path)
            and edition['pdf_advertised_url'] == advertised and edition['pdf_parent'] == viewer
            and pdf == edition['pdf_final_url'] == ORIGIN + path and edition['id'] == digest(pdf.encode())
            and edition['title'] == title
            and (pdf not in receipts or receipts[pdf][0] == viewer), 'DCD PDF does not match the retained viewer')


def verify_camara_supplements(coverage, result, receipts, bodies):
    """Bind successful and absent supplemental volumes to their published form controls."""
    day = date.fromisoformat(coverage['date'])
    require(result['window'] == [day.isoformat(), day.isoformat()] and coverage['url'] == INDEX
            and receipts[INDEX] == (LIBRARY, coverage['sha256']), 'DCD supplemental form has no published provenance')
    form = _Markup(bodies.read(coverage['sha256']))
    section = form.one('form', id='frm_dcd')
    options = form.one('select', inside=section, id='txSuplemento')
    require([form.attr(node, 'value') for node in form.find('option', inside=options)] ==
            ['', *map(str, range(1, 27))], 'Missing exact DCD supplemental volume controls')
    attempts = {}
    for item in coverage['volumes']:
        number = item['volume']
        fields = {'selCodColecaoCsv': 'D', 'Datain': f'{day.day}/{day.month}/{day.year}', 'txSuplemento': str(number)}
        url = ORIGIN + '/dc_20b.asp?' + urlencode(fields)
        require(type(number) is int and 1 <= number <= 26 and number not in attempts and item['url'] == url,
                'Invalid DCD supplemental volume claim')
        if item['state'] == 'absent':
            require(receipts[url] == (INDEX, item['sha256']), 'Missing exact supplemental absence response')
            response = _Markup(bodies.read(item['sha256']))
            paragraph = response.one('p')
            require(response.text(paragraph).casefold() == ('documento não encontrado no banco de dados. verifique no '
                    'calendário da respectiva coleção se existe documento na data pesquisada.')
                    and _linked_url(response.attr(response.one('a', inside=paragraph), 'href'), url) == CALENDAR,
                    'DCD supplemental absence response has changed')
        else:
            viewer = item['viewer']
            require(item['state'] == 'listed' and receipts[viewer] == (url, item['sha256'])
                    and any(edition['url'] == viewer for edition in result['editions']), 'Missing DCD supplemental viewer')
        attempts[number] = item['state']
    failed = {gap['volume'] for gap in result['gaps'] if gap.get('kind') == SUPPLEMENTS and 'volume' in gap}
    require(set(attempts).isdisjoint(failed) and set(attempts) | failed == set(range(1, 27))
            and coverage['edition_count'] == list(attempts.values()).count('listed'),
            'DCD supplemental inventory does not account for all volumes')
