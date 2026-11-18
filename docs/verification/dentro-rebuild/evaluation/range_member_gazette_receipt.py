"""Reconstruct member gazette date inventories from retained publisher responses."""
from collections import defaultdict
from datetime import date, timedelta
import re
import unicodedata
from urllib.parse import urlencode

from range_receipt import REDIRECTS, decode, digest, require


DPMG = 'https://defensoria.mg.def.br/'
DPMG_ORIGIN = 'https://gerais.defensoria.mg.def.br'
DPMG_APP = DPMG_ORIGIN + '/publico/diarioeletronico/'
DPMG_SEARCH = DPMG_ORIGIN + '/projeto-externo/service/dodp_externo/pesquisa-dados-dodp/'
TCESP = 'https://www.tce.sp.gov.br/'
TCESP_PUBLISHER = 'https://doe.tce.sp.gov.br/'
MONTHS = 'janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro'.split()


def _links(html, attrs):
    return {html.attrs(index)[attrs] for index in html.select(f'a[{attrs}]')}


def _dpmg_indexes(home, window, row, coverage, receipts, bodies, html):
    landing, script = home + 'diario_oficial/', DPMG_APP + 'js/app.js'
    fields = dict(zip(('dataInicial', 'dataFinal'), [day.strftime('%d/%m/%Y') for day in window], strict=True))
    search = DPMG_SEARCH + '?' + urlencode(fields)
    require(coverage['url'] == search and coverage['source_url'] == script
            and receipts[landing][0] == home and receipts[DPMG_APP][0] == landing
            and receipts[script][0] == DPMG_APP and receipts[search] == (script, coverage['sha256']),
            'DPMG search lacks a rooted publisher response')
    require(landing in _links(html(bodies.read(receipts[home][1])), 'href'), 'DPMG homepage lacks its gazette link')
    frames = html(bodies.read(receipts[landing][1]))
    require([frames.attrs(index)['src'] for index in frames.select('iframe#iframeheight[src]')] == [DPMG_APP],
            'DPMG gazette lacks its publisher application')
    app = html(bodies.read(receipts[DPMG_APP][1]))
    require(any(app.attrs(index).get('href') == '/publico/diarioeletronico/js/app.js'
                for index in app.select('link[rel=preload]')), 'DPMG application lacks its publisher script')
    script_body = bodies.read(receipts[script][1])
    require(all(needle in script_body for needle in
                (b'/dodp_externo/pesquisa-dados-dodp/', b'dataInicial:', b'dataFinal:')),
            'DPMG script does not specify the date search')
    inventory, seen = defaultdict(list), set()
    for item in decode(bodies.read(coverage['sha256'])):
        day, path = item['dataHoraPublicacao'], item['urlDownload']
        require(window[0].isoformat() <= day <= window[1].isoformat() and item['publicado'] is True
                and re.fullmatch(r'/file-dodp/service/download/DODP/[a-f0-9-]{36}/publico', path) and path not in seen,
                'Unqualified DPMG edition row')
        inventory[day].append(DPMG_ORIGIN + path)
        seen.add(path)
    return {day.isoformat(): (search, coverage['sha256'], inventory[day.isoformat()]) for day in _days(window)}


def _tcesp_indexes(home, window, row, coverage, receipts, bodies, html):
    landing = home + 'diariooficial'
    require(coverage['url'] == TCESP_PUBLISHER and receipts[TCESP_PUBLISHER] == (landing, coverage['sha256'])
            and any(item['url'] == landing and item['parent'] == home and item['status'] in REDIRECTS
                    for item in row['requests']), 'TCESP calendar lacks its publisher redirect')
    require(landing in _links(html(bodies.read(receipts[home][1])), 'href'), 'TCESP homepage lacks its gazette link')
    raw = bodies.read(coverage['sha256'])
    require(html(raw).select('div#sandbox-container') and b'https://doe.tce.sp.gov.br/json/file/' in raw,
            'TCESP page does not specify a date calendar')
    inventory = {}
    for day in _days(window):
        url = TCESP_PUBLISHER + f'json/file/{day.year}/{day.month}/{day.day}'
        if not any(index['url'] == url for index in coverage['days']):
            require(coverage['status'] == 'partial' and any(gap['url'] == url and gap.get('date') == day.isoformat()
                       for gap in row['gaps']), 'TCESP calendar lost a date without a recorded gap')
            continue
        parent, key = receipts[url]
        require(parent == TCESP_PUBLISHER, 'TCESP date is outside the publisher calendar')
        data = decode(bodies.read(key))
        require(isinstance(data, dict) and set(data) == {'file'}, 'Unrecognized TCESP date response')
        files = data['file']
        paths = [] if files is None else files if isinstance(files, list) else [files]
        require(len(paths) <= 2 and len(set(paths)) == len(paths)
                and all(p.startswith(f'/pdf/{day:%Y/%m}/') and day.isoformat() in p and p.endswith('.pdf') for p in paths),
                'Unqualified TCESP edition row')
        inventory[day.isoformat()] = url, key, [TCESP_PUBLISHER[:-1] + path for path in paths]
    return inventory


def _days(window):
    return (window[0] + timedelta(days=offset) for offset in range((window[1] - window[0]).days + 1))


def _printed_dates(head, edition, dpmg):
    require(edition['date_basis'] == ('publication_date' if dpmg else 'disclosure_date'), 'Edition lost its date basis')
    cleaned = ''.join(letter for letter in unicodedata.normalize('NFD', head.casefold())
                      if unicodedata.category(letter) != 'Mn')
    if dpmg:
        day = date.fromisoformat(edition['date']).strftime('%d/%m/%Y')
        require(f'edicao de {day}' in cleaned and 'diario oficial eletronico da defensoria publica' in cleaned,
                'DPMG native text has a different printed edition date')
        return
    match = re.search(r'data de disponibilizacao:[^\n]+', cleaned)
    require(match and 'data de publicacao:' in match[0], 'TCESP native text lost the two printed dates')
    disclosure, publication = match[0].split('data de publicacao:')
    for label, key in ((disclosure, 'date'), (publication, 'published_on')):
        stamp = date.fromisoformat(edition[key])
        require(f'{stamp.day} de {MONTHS[stamp.month - 1]} de {stamp.year}' in label,
                'TCESP native text has a different printed date')


def _verify_editions(row, coverage, expected, receipts, bodies, dpmg):
    ordered = [dict(date=day, url=url, sha256=key, edition_urls=urls) for day, (url, key, urls) in expected.items()]
    require(coverage['days'] == ordered, 'Member gazette days differ from the publisher inventory')
    expected_editions = {pdf: (day, url) for day, (url, _, urls) in expected.items() for pdf in urls}
    editions = {edition['pdf_url']: edition for edition in row['editions']}
    require(len(editions) == len(row['editions']) and editions.keys() <= expected_editions.keys(),
            'Member gazette adds or repeats an edition')
    for missing in expected_editions.keys() - editions.keys():
        require(coverage['status'] == 'partial' and any(gap['url'] == missing for gap in row['gaps']),
                'Member gazette lost an edition without a recorded gap')
    attachments = {entry['url']: entry for entry in row['attachments']}
    pages_by_url = {}
    for pdf, edition in editions.items():
        day, parent = expected_editions[pdf]
        key = edition['pdf_sha256']
        require(edition['date'] == day and edition['url'] == parent and receipts[pdf] == (parent, key)
                and edition['id'] == digest(pdf.encode()) and bodies.read(key).startswith(b'%PDF-'),
                'Member gazette edition differs from its retained publication')
        attachment = attachments.get(pdf)
        if attachment is None:
            require(any(gap['url'] == pdf and gap['kind'] == 'edition_body' for gap in row['gaps']),
                    'Member gazette lacks its native page evidence')
            continue
        require(attachment['pdf_sha256'] == attachment['source_sha256'] == key, 'Member gazette PDF has a changed hash')
        pages = bodies.read(attachment['page_text_sha256']).decode().split('\f')
        require(len(pages) == attachment['pages'], 'Member gazette native page count changed')
        _printed_dates(pages[0], edition, dpmg)
        pages_by_url[pdf] = pages
    for lead in (lead for lead in row['publications'] if lead['kind'] == 'page_lead'):
        pdf = lead['url']
        edition, attachment, pages = editions[pdf], attachments[pdf], pages_by_url[pdf]
        require(lead['edition_id'] == edition['id'] and lead['date'] == edition['date']
                and lead['pdf_sha256'] == edition['pdf_sha256'] and lead['page_text_sha256'] == attachment['page_text_sha256']
                and 1 <= lead['page'] <= len(pages) and pages[lead['page'] - 1].strip()
                and (dpmg or (lead['date_basis'], lead['published_on']) == ('disclosure_date', edition['published_on'])),
                'Member gazette lead has no matching native page and date')


def verify_member_gazette(row, home, bounds, coverage, receipts, bodies, html):
    """Validate the reported inventory and the exact retained bytes for both publisher protocols."""
    dpmg = home == DPMG
    require(home in (DPMG, TCESP) and coverage['status'] in ('checked', 'partial')
            and coverage['kind'] == ('dpmg_publication_calendar' if dpmg else 'tcesp_disclosure_calendar')
            and coverage['date_basis'] == ('publication_date' if dpmg else 'disclosure_date'),
            'Unexpected member gazette protocol')
    window = tuple(map(date.fromisoformat, bounds))
    parse = _dpmg_indexes if dpmg else _tcesp_indexes
    inventory = parse(home, window, row, coverage, receipts, bodies, html)
    _verify_editions(row, coverage, inventory, receipts, bodies, dpmg)
