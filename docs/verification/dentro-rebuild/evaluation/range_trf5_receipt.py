"""Independently check the TRF5 monthly inventory and its retained edition captures."""
from datetime import date, datetime, timedelta
import re
import unicodedata

from range_receipt import TRF5_DIARY, TRF5_FORM, TRF5_HOME, canonical, digest, require


KIND = 'trf5_administrative_editions'
CALENDAR = TRF5_HOME + 'index.php/feriados'
MONTHS = 'janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro'.split()
DAY = re.compile(r'(?:(\d\d)(?:\.(\d\d)\.(20\d\d))? a )?(\d\d)\.(\d\d)\.(20\d\d) \(')


def _one(values, message):
    require(len(values) == 1, message)
    return values[0]


def _fold(text):
    return ''.join(char for char in unicodedata.normalize('NFD', text.casefold())
                   if not unicodedata.combining(char))


def _date(text):
    return datetime.strptime(text, '%d/%m/%Y').date()


def _form(rows, phase, choice, key, limit=None):
    matched = [i for i, item in enumerate(rows[:limit]) if item.get('trf5_phase') == phase
               and item.get('trf5_selector') == choice and item.get('sha256') == key]
    require(matched, f'Missing retained TRF5 {phase} form')
    return matched[-1]


def _selected(page, field, value, caption):
    node = _one([index for index in page.select('select[name]')
                 if page.attrs(index).get('name') == 'frmVisao:' + field], 'Missing TRF5 search selector')
    option = _one(page.select('option[selected]', node), 'Missing unique TRF5 filter choice')
    require(page.attrs(option).get('value') == value and _fold(page.text(option)) == _fold(caption),
            'TRF5 list does not acknowledge its official court, edition and month filters')


def _rows(index, requests, bodies, html):
    month = index['month']
    year, month_num = map(int, month.split('-'))
    require(index['kind'] == KIND and index['url'] == TRF5_FORM and index['listing_urls'] == [TRF5_DIARY, TRF5_FORM]
            and index['sha256'] == index['inventory_sha256'], 'Unrecognized TRF5 inventory')
    listing_pos = _form(requests, 'list', month, index['listing_sha256'])
    months_pos = _form(requests, 'months', month, index['months_sha256'], listing_pos)
    _form(requests, 'landing', None, index['landing_sha256'], months_pos)
    inventory_pos = listing_pos
    if index['listing_sha256'] != index['inventory_sha256']:
        inventory_pos = _form(requests, 'expand', month, index['inventory_sha256'])
        require(inventory_pos > listing_pos, 'TRF5 expanded inventory precedes its exact search')
    listing = html(bodies.read(index['listing_sha256']))
    for field, key, caption in [('orgao', '5', 'Tribunal Regional Federal da 5ª Região'),
                                ('edicao', '2', 'Administrativo'), ('periodo', str(year), str(year)),
                                ('meses', f'{month_num:02d}', MONTHS[month_num - 1])]:
        _selected(listing, field, key, caption)
    counts = [int(match[1]) for node in listing.select('td')
              if (match := re.fullmatch(r'Total de itens:\s*([0-9]{1,3})', listing.text(node)))]
    require(counts == [index['inventory_rows']] and 1 <= counts[0] <= 100, 'Unverified TRF5 month total')
    page = html(bodies.read(index['inventory_sha256']))
    table = _one([n for n in page.select('table') if page.attrs(n).get('id') == 'frmPesquisa:tDiarios'],
                 'Missing TRF5 edition table')
    require([page.text(n) for n in page.select('th', table)]
            == ['Descrição', 'Edição', 'Data de Disponibilização', 'Arquivo', 'Prorrogação'],
            'Unexpected TRF5 table scope')
    output = {}
    for ordinal, row in enumerate(page.select('tr.rich-table-row', table)):
        cells = page.select('td', row)
        require(len(cells) == 5 and page.text(cells[1]) == 'Administrativo', 'Unexpected TRF5 edition row')
        title = re.fullmatch(r'Diário Eletrônico Administrativo TRF5 ([1-9][0-9]{0,3}[.][0-9]{1,2}/20\d{2})',
                             page.text(cells[0]))
        stamp = _date(page.text(cells[2]))
        link = _one(page.select('a[onclick]', cells[3]), 'Missing TRF5 edition control')
        action = re.fullmatch(r"return oamSubmitForm\('frmPesquisa','(frmPesquisa:tDiarios:" + str(ordinal) +
                              r":j_id\d{1,5})','_blank',\[\]\);", page.attrs(link)['onclick'])
        require(title and action and title[1].endswith('/' + str(year))
                and stamp.isoformat().startswith(month) and title[1] not in output,
                'Unexpected TRF5 edition identity or month')
        output[title[1]] = (stamp, action[1], inventory_pos)
    require(len(output) == counts[0], 'Incomplete TRF5 month inventory')
    return output


def _calendar(page):
    heading = _one(page.select('h1.site-title'), 'Missing exact TRF5 calendar heading')
    title = re.fullmatch(r'Feriados e Pontos Facultativos — Ano de (20\d{2})', page.text(heading))
    require(title, 'Wrong TRF5 calendar year')
    holidays = set()
    for group in ('titulo-feriados', 'titulo-pontos'):
        section = _one([i for i in page.select('section[aria-labelledby]') if page.attrs(i)['aria-labelledby'] == group],
                       'Missing TRF5 calendar closure group')
        for cell in page.select('td', section):
            for node in page.select('li', cell) or [cell]:
                match = DAY.match(page.text(node))
                require(match, 'TRF5 calendar has an unqualified closure date')
                a, b, c, d, m, y = match.groups()
                end = date(int(y), int(m), int(d))
                start = date(int(c or y), int(b or m), int(a or d))
                require(start.year == end.year == int(title[1]) and 0 <= (end - start).days <= 14,
                        'TRF5 closure outside its calendar year')
                holidays.update(start + timedelta(days=offset) for offset in range((end-start).days + 1))
    return int(title[1]), holidays


def _dates(stamp, calendar, start, end):
    published = None
    if calendar:
        year, holidays = calendar
        for offset in range(1, 15):
            next_day = stamp + timedelta(days=offset)
            if next_day.year != year:
                break
            if next_day.weekday() < 5 and next_day not in holidays:
                published = next_day
                break
    return {'available_on': stamp.isoformat(), 'published_on': published.isoformat() if published else None,
            'in_availability_window': start <= stamp <= end,
            'in_publication_window': published is not None and start <= published <= end}


def _verify_editions(payload, expected, bodies):
    requests = payload['requests']
    covered = set()
    for item in payload['editions']:
        serial, stamp = item['edition'], item['available_on']
        choice = f'{stamp}:{serial}'
        require(choice in expected, 'TRF5 added an edition outside its selected archive rows')
        dates, action, index_pos = expected[choice]
        checksum = item['pdf_sha256']
        position = _form(requests, 'edition', choice, checksum)
        require(position > index_pos and requests[position]['trf5_control'] == action and choice not in covered
                and item['reader'] == KIND and item['url'] == TRF5_DIARY and item['pdf_url'] == TRF5_FORM
                and item['date'] == stamp and item['published_on'] == dates['published_on']
                and item['id'] == digest(canonical([KIND, stamp, serial])), 'TRF5 edition differs from its archive row')
        raw = bodies.read(checksum)
        attachments = [entry for entry in payload['attachments'] if entry.get('edition_id') == item['id']]
        attachment = _one(attachments, 'Missing TRF5 native edition evidence')
        require(raw.startswith(b'%PDF-') and b'%%EOF' in raw[-1024:] and attachment['pdf_sha256'] == checksum
                and attachment['pages'] == item['pdf_expected_pages'], 'TRF5 original PDF evidence mismatch')
        pages = bodies.read(attachment['page_text_sha256']).decode().split('\f')
        require(len(pages) == attachment['pages'] and all(
                re.search(rf'diario eletronico administrativo trf5\s+nº\s*{re.escape(serial)}',
                          _fold(page[:450])) for page in pages), 'TRF5 native pages differ from their edition')
        covered.add(choice)
    missing = expected.keys() - covered
    edition_gaps = {f'{gap.get("date")}:{gap.get("edition")}' for gap in payload['gaps']
                    if gap.get('kind') == KIND and gap.get('url') == TRF5_FORM}
    require(missing <= edition_gaps, 'TRF5 has missing edition bodies without specific gaps')


def verify_trf5(payload, indexes, receipts, bodies, window, html, link):
    """Qualify TRF5 editions against exact retained form controls and date views."""
    home = html(bodies.read(receipts[TRF5_HOME][1]))
    require({link(home, n, TRF5_HOME) for n in home.select('a[href]')
             if home.text(n).casefold() == 'diário eletrônico da jf 5ª região'} == {TRF5_DIARY},
            'TRF5 diary was not linked by the official court')
    requests = payload['requests']
    start, end = map(date.fromisoformat, window)
    expected = {}
    for index in indexes:
        cal_digest = index['calendar_sha256']
        calendar = None
        if cal_digest is not None:
            require(receipts.get(CALENDAR) == (TRF5_HOME, cal_digest)
                    and CALENDAR in {link(home, n, TRF5_HOME) for n in home.select('a[href]')
                                     if home.text(n).casefold() == 'feriados'}, 'Missing exact court calendar capture')
            calendar = _calendar(html(bodies.read(cal_digest)))
        selected = {}
        for serial, (stamp, action, position) in _rows(index, requests, bodies, html).items():
            dates = _dates(stamp, calendar, start, end)
            if dates['in_availability_window'] or dates['in_publication_window']:
                selected[serial] = {'edition': serial, **dates}
                key = f'{stamp.isoformat()}:{serial}'
                require(key not in expected, 'TRF5 repeats an edition across monthly results')
                expected[key] = (dates, action, position)
        require(len(index['editions']) == len(selected) and {row['edition']: row for row in index['editions']} == selected,
                'TRF5 selected editions differ across availability and legal dates')
    _verify_editions(payload, expected, bodies)
