"""Independently validate an exported date-range receipt without network or SQL."""
import argparse
import base64
from collections import Counter, defaultdict
from datetime import date, timedelta
import gzip
from hashlib import sha256
from html.parser import HTMLParser
import ipaddress
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urldefrag, urljoin, urlsplit

PUBLISHERS = {'dou', 'mg-jornal', 'dom'}
PRIMARY_SECTIONS = {'DO1', 'DO2', 'DO3'}
REDIRECTS = {301, 302, 303, 307, 308}
HISTORICAL_WINDOW = ('2026-11-09', '2026-11-15')
DOM = 'https://api-dom.pbh.gov.br/api/v1'
MG = 'https://www.jornalminasgerais.mg.gov.br/api/v1/Jornal/'
ALMG_INDEX = 'https://dadosabertos.almg.gov.br/api/v2/diario_legislativo/pesquisa'
ALMG_PAGE_SIZE = 20
CAMARA_INDEX = 'https://www.camara.leg.br/boletim-administrativo/calendario'
TCE_ORIGIN = 'https://doc.tce.mg.gov.br'
TJMG_INDEX = 'https://dje.tjmg.jus.br/diarioJudiciarioMesAno.do'
TRF4_MONTH_FORM = 'https://www.trf4.jus.br/trf4/diario/edicoes_anteriores.php'
TRF4_MONTH_SCRIPT = re.compile(
    r'https://www[.]trf4[.]jus[.]br/trf4/diario/js/js_consulta_diario[.]js\?[a-zA-Z0-9.-]{1,80}')
TRF5_HOME = 'https://www.trf5.jus.br/'
TRF5_PROFILE = 'https://www.cnj.jus.br/poder-judiciario/tribunais/tribunal-regional-federal-da-5a-regiao-trf5/'
TRF5_DIARY = 'https://www4.trf5.jus.br/diarioeletinternet/'
TRF5_FORM = TRF5_DIARY + 'paginas/consultas/consultaDiario.faces'
TRF5_FORM_EDGES = {'landing': (TRF5_DIARY, TRF5_HOME, 'GET'), 'months': (TRF5_FORM, TRF5_DIARY, 'POST'),
                   'list': (TRF5_FORM, TRF5_FORM, 'POST'), 'expand': (TRF5_FORM, TRF5_FORM, 'POST'),
                   'edition': (TRF5_FORM, TRF5_FORM, 'POST')}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_keys(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), 'Duplicate JSON field')
    return result


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique_keys)


def read_lines(path):
    require(path.is_file() and not path.is_symlink(), f'Expected regular JSONL file: {path}')
    with path.open('rb') as stream:
        return [decode(line) for line in stream if line.strip()]


def digest(raw):
    return sha256(raw).hexdigest()


def hex_digest(value):
    require(isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value), 'Malformed SHA-256')
    return value


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def public_url(value):
    require(isinstance(value, str) and 0 < len(value) <= 2048 and all(ord(c) > 32 for c in value), 'Malformed URL')
    parsed = urlsplit(value)
    host = parsed.hostname
    require(parsed.scheme == 'https' and host and parsed.netloc == host and not parsed.fragment
            and '.' in host and not host.endswith(('.local', '.localhost', '.localdomain', '.internal', '.test', '.invalid'))
            and all(re.fullmatch(r'[a-z0-9-]{1,63}', part) for part in host.split('.')), 'Expected canonical public HTTPS URL')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError('IP literal in public URL')
    path = unquote(parsed.path)
    require(parsed.path and '\\' not in path and unquote(path) == path and not {'.', '..'} & set(path.split('/')),
            'Ambiguous URL path')
    return value


class Bodies:
    def __init__(self, directory):
        require(directory.is_dir() and not directory.is_symlink(), f'Expected body directory: {directory}')
        self.directory = directory
        self.sizes = {}

    def check(self, key, size=None):
        key = hex_digest(key)
        if key not in self.sizes:
            path = self.directory / key
            require(path.is_file() and not path.is_symlink(), f'Missing retained body {key}')
            hasher, count = sha256(), 0
            with path.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    hasher.update(block)
                    count += len(block)
            require(hasher.hexdigest() == key, f'Body SHA-256 mismatch: {key}')
            self.sizes[key] = count
        require(size is None or self.sizes[key] == size, f'Body length mismatch: {key}')
        return key

    def read(self, key):
        return (self.directory / self.check(key)).read_bytes()


def _trf5_form_request(root, row):
    if 'trf5_phase' not in row:
        return False
    phase = row['trf5_phase']
    choice, control = row['trf5_selector'], row['trf5_control']
    require(root == TRF5_PROFILE and TRF5_FORM_EDGES.get(phase) == (row['url'], row['parent'], row['method'])
            and row['status'] == 200 and row['cached'] is False and row.get('sha256'),
            'Unknown TRF5 archive request')
    if phase == 'edition':
        require(isinstance(choice, str) and re.fullmatch(r'20\d{2}-\d{2}-\d{2}:[1-9]\d{0,3}[.]\d{1,2}/20\d{2}', choice)
                and isinstance(control, str) and re.fullmatch(r'frmPesquisa:tDiarios:\d{1,3}:j_id\d{1,5}', control),
                'Invalid TRF5 edition control')
    elif phase == 'landing':
        require(choice is None and control is None, 'Unexpected TRF5 landing selector')
    else:
        require(isinstance(choice, str) and re.fullmatch(r'20\d{2}-(?:0[1-9]|1[0-2])', choice) and control is None,
                'Invalid TRF5 month selector')
    return True


def request_evidence(root, rows, bodies):
    reachable, receipts, physical = set(), {}, Counter()
    for row in rows:
        url, parent = public_url(row['url']), row['parent']
        if parent is not None:
            public_url(parent)
        require((url == root and parent is None) or parent in reachable, f'Unrooted HTTP request: {url}')
        method, status, key = row['method'], row['status'], row.get('sha256')
        size, cached = row.get('bytes'), row['cached']
        require(method in ('GET', 'POST') and (status is None or type(status) is int and 100 <= status <= 599)
                and type(cached) is bool and (size is None or type(size) is int and size >= 0), 'Malformed HTTP receipt')
        require(not cached or (method == 'GET' and status == 200 and key), 'Invalid cached HTTP receipt')
        public_form = (method == 'POST' and url == TRF4_MONTH_FORM and parent
                       and TRF4_MONTH_SCRIPT.fullmatch(parent))
        trf5_form = _trf5_form_request(root, row)
        if key is not None:
            require((method == 'GET' or public_form or trf5_form) and type(size) is int and size > 0, 'Invalid public body reference')
            bodies.check(key, size)
        elif method == 'GET':
            require(not size, 'Public GET bytes have no retained body')
        if status in REDIRECTS and method == 'GET' or status == 200 and (key or method == 'POST'):
            reachable.add(url)
        # Each month's form shares one URL. The specialized verifier binds its separate body digest.
        if status == 200 and key and not public_form and not trf5_form:
            if url in receipts:
                require(receipts[url][1] == key, f'Conflicting accepted bytes for {url}')
            receipts[url] = (parent, key)
        physical['cached' if cached else 'requests'] += 1
        if key and not cached:
            physical['retained_response_bytes'] += size
    return receipts, physical


class PublisherHTML(HTMLParser):
    def __init__(self, raw):
        super().__init__()
        self.parameters = []
        self.links = []
        self.in_parameters = False
        self.feed(raw.decode('utf-8'))
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])
        if tag == 'script' and attrs.get('id') == 'params' and attrs.get('type') == 'application/json':
            self.in_parameters = True

    def handle_endtag(self, tag):
        if tag == 'script':
            self.in_parameters = False

    def handle_data(self, data):
        if self.in_parameters:
            self.parameters.append(data)


def dou_inventory(day, receipts, bodies):
    stamp = date.fromisoformat(day).strftime('%d-%m-%Y')
    sections, extra = {}, set()
    for url, (_, key) in receipts.items():
        route = urlsplit(url)
        if route.hostname != 'www.in.gov.br':
            continue
        query = parse_qs(route.query)
        if route.path.endswith('/getTags') and query == {'date': [day]}:
            try:
                flags = decode(bodies.read(key))['serializable']['jsonObject']
            except (KeyError, TypeError, ValueError):
                flags = {}
            if isinstance(flags, dict):
                extra.update(code for code, active in flags.items() if active is True)
        if query.get('data') != [stamp] or set(query) != {'data', 'secao'} or len(query['secao']) != 1:
            continue
        try:
            params = PublisherHTML(bodies.read(key)).parameters
            value = decode(params[0]) if len(params) == 1 else None
        except ValueError:
            continue
        if not isinstance(value, dict):
            continue
        section = query['secao'][0].upper()
        returned = value.get('section', '').upper().split(',')
        if value.get('dateUrl') != stamp or not returned or returned[0] != section or not isinstance(value.get('jsonArray'), list):
            continue
        flags = value.get('typeNormDay', {})
        if isinstance(flags, dict):
            extra.update(code for code, active in flags.items() if active is True)
        sections[url] = (section, value['jsonArray'])
    required = PRIMARY_SECTIONS | extra
    return sections, required <= {section for section, _ in sections.values()}


def dom_inventory(day, receipts, bodies):
    listing = f'{DOM}/edicoes/buscarpublicacaopordata?data={day}'
    if listing not in receipts:
        return {}, {}, False
    envelope = decode(bodies.read(receipts[listing][1]))
    require(envelope['success'] is True and isinstance(envelope['data'], list), 'Invalid DOM date inventory')
    editions, summaries = {}, {}
    for row in envelope['data']:
        identity = row['id']
        require(type(identity) is int and identity > 0 and identity not in editions and row['dt_publicacao'] == day,
                'Invalid DOM edition identity or date')
        url = f'{DOM}/edicoes/{identity}/sumario'
        editions[identity] = url
        if url in receipts:
            require(receipts[url][0] == listing, 'DOM summary is unrelated to its date inventory')
            try:
                summaries[url] = dom_acts(bodies.read(receipts[url][1]))
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
    return editions, summaries, len(summaries) == len(editions)


def dom_acts(raw):
    envelope = decode(raw)
    require(envelope['success'] is True and isinstance(envelope['data'], list), 'Invalid DOM summary')
    rows, acts = list(envelope['data']), {}
    while rows:
        item = rows.pop()
        if item.get('tipo') == 'O' and isinstance(item.get('filhos'), list):
            rows.extend(item['filhos'])
        else:
            native = item['id']
            require(item['tipo'] == 'A' and type(native) is int and native > 0 and str(native) not in acts,
                    'Invalid or duplicate DOM act')
            acts[str(native)] = item
    return acts


def mg_inventory(day, receipts, bodies):
    url = f'{MG}ObterEdicaoPorDataPublicacao?dataPublicacao={day}'
    if url not in receipts:
        return {}, False
    envelope = decode(bodies.read(receipts[url][1]))
    require(envelope.get('erros') == [] and 'dados' in envelope, 'Invalid MG date envelope')
    value = envelope['dados']
    if value is None:
        return {}, True
    require(value['dataPublicacao'] in (day, f'{day}T00:00:00'), 'MG date envelope returned a different date')
    editions = {row['id']: row['descricao'] for row in value['cadernos']}
    require(len(editions) == len(value['cadernos']), 'Duplicate MG caderno ID')
    return editions, True


def archive_pdf(raw):
    data = decode(raw)['dados']
    archive = data.get('arquivoCadernoPrincipal', data)
    signed = base64.b64decode(archive['arquivo'], validate=True)
    if signed.startswith(b'%PDF-'):
        return signed
    # The publisher wraps PDF bytes in one CMS OCTET STRING followed by signer metadata.
    signed_oid = bytes.fromhex('06092a864886f70d010702')
    data_oid = bytes.fromhex('06092a864886f70d010701')
    prefix = signed[:1024]
    require(signed_oid in prefix, 'MG archive is not recognized SignedData')
    marker = data_oid + b'\xa0\x80\x04'
    position = prefix.find(marker, prefix.index(signed_oid) + len(signed_oid))
    require(position >= 0, 'MG archive has no encapsulated PDF')
    offset = position + len(marker)
    require(offset < len(signed), 'MG archive omits the encapsulated length')
    flag = signed[offset]
    length_width = flag & 127 if flag >= 128 else 0
    require(flag != 128 and length_width <= 4 and offset + 1 + length_width <= len(signed),
            'MG archive has an unsupported encapsulated length')
    start = offset + 1 + length_width
    length = int.from_bytes(signed[offset + 1:start], 'big') if length_width else flag
    require(start + length <= len(signed), 'MG archive contains incomplete PDF bytes')
    return signed[start:start + length]


def attachment_evidence(adapter, attachments, receipts, bodies):
    results = {}
    for item in attachments:
        url, source = public_url(item['url']), hex_digest(item['source_sha256'])
        require(url in receipts and receipts[url][1] == source, 'Edition PDF refers to unrooted bytes')
        raw = bodies.read(source)
        pdf = archive_pdf(raw) if adapter == 'mg-jornal' else raw
        require(pdf.startswith(b'%PDF-') and b'%%EOF' in pdf[-1024:] and digest(pdf) == hex_digest(item['pdf_sha256']),
                'Derived edition PDF does not match its source')
        text = bodies.read(item['page_text_sha256']).decode('utf-8')
        require(type(item['pages']) is int and item['pages'] > 0 and len(text.split('\f')) == item['pages'],
                'Derived page-text count differs')
        require(url not in results, 'Duplicate edition attachment receipt')
        results[url] = item
    return results


class TCEIndex(HTMLParser):
    """Bind exact PDF calls to a labeled calendar cell or a daily edition list."""

    def __init__(self, raw):
        super().__init__()
        self.cells, self.daily, self.cell = [], [], None
        self.previous = []
        self.calendar = False
        self.feed(raw.decode('utf-8'))
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        classes = (attrs.get('class') or '').split()
        if tag == 'table':
            self.calendar = 'tabela_calendario' in classes
        if tag == 'input' and 'btn_proximo' in classes:
            self.previous.append(attrs.get('onclick'))
        if tag == 'td' and self.calendar:
            self.cell = {'text': [], 'calls': [], 'empty': False, 'single': 'diario_unico' in classes}
        if tag == 'div' and self.cell is not None and 'data_vazia' in classes:
            self.cell['empty'] = True
        if tag != 'a':
            return
        values = [value for key, value in attributes if key == 'onclick']
        call = values[0] if len(values) == 1 else None
        if self.cell is not None:
            self.cell['calls'].append(call)
        if 'lista_diario' in classes:
            self.daily.append(call)

    def handle_endtag(self, tag):
        if tag == 'td' and self.cell is not None:
            self.cells.append(self.cell)
            self.cell = None
        if tag == 'table':
            self.calendar = False

    def handle_data(self, data):
        if self.cell is not None:
            self.cell['text'].append(data)


def tce_documents(path, query, raw, day):
    expected = {'mes': [str(day.month)], 'ano': [str(day.year)]}
    index = TCEIndex(raw)
    if path == '/Home/RetornaDiarios/':
        require(query == {**expected, 'dia': [str(day.day)]} and len(index.daily) >= 2,
                'TCE edition list does not establish the claimed day')
        calls = index.daily
    else:
        previous = day.replace(day=1) - timedelta(days=1)
        prior_call = f'BuscaCalendario({previous.month}, {previous.year});'
        require(path == '/Home/BuscaCalendario/' and query == expected and index.previous == [prior_call],
                'Unexpected TCE calendar route or month')
        cells = [cell for cell in index.cells if ''.join(cell['text']).strip() == str(day.day)]
        require(len(cells) == 1, 'TCE edition has no unique calendar day')
        cell, = cells
        calls = cell['calls']
        require((cell['empty'] and not calls) or (cell['single'] and not cell['empty'] and len(calls) == 1),
                'TCE calendar day does not establish an edition inventory')
    documents = {}
    for call in calls:
        match = re.fullmatch(r"AbreDiario\('(/Home/ViewDiario/[^/?#']+\.[pP][dD][fF])'\);?", call or '')
        require(match, 'TCE calendar has an invalid PDF link')
        url = public_url(TCE_ORIGIN + match[1])
        stamp = re.match(r'\d{4}_\d{2}_\d{2}', match[1].rsplit('/', 1)[-1])
        require(stamp is None or stamp[0] == day.strftime('%Y_%m_%d'), 'TCE PDF date differs from its calendar day')
        require(url not in documents, 'Duplicate TCE edition PDF')
        documents[url] = digest(url.encode())
    return documents


def almg_page(listing, raw):
    require(listing.partition('?')[0] == ALMG_INDEX, 'Unexpected ALMG archive index route')
    page = decode(raw)['list']
    require(isinstance(page, dict), 'Missing ALMG archive envelope')
    rows = page.get('lista', [] if page.get('numeroOcorrencias') == 0 else None)
    require(isinstance(rows, list), 'Missing ALMG archive rows')
    return page, rows


def almg_archive(coverage, window, editions, receipts, bodies):
    listing_urls = coverage['listing_urls']
    require(coverage['window'] == window and coverage['url'] == ALMG_INDEX
            and coverage['status'] == 'complete' and 1 <= len(listing_urls) <= 20,
            'ALMG archive coverage does not identify its retained window')
    start, end = window
    query = {'ini': [start.replace('-', '')], 'fim': [end.replace('-', '')],
             'tipos': ['5533'], 'tp': [str(ALMG_PAGE_SIZE)]}
    inventory, count = set(), 0
    for number, url in enumerate(listing_urls, 1):
        require(parse_qs(urlsplit(url).query, keep_blank_values=True) == {**query, 'p': [str(number)]},
                'ALMG archive query differs from the requested window, document types or page')
        page, rows = almg_page(url, bodies.read(receipts[url][1]))
        total = page.get('numeroOcorrencias')
        require(type(total) is int and 0 <= total <= ALMG_PAGE_SIZE * 20,
                'Invalid ALMG archive document count')
        pages = (total + ALMG_PAGE_SIZE - 1) // ALMG_PAGE_SIZE
        expected = {'totalPaginas': pages, 'numeroPagina': number, 'tamanhoPagina': ALMG_PAGE_SIZE}
        require(all(type(page.get(key)) is int and page[key] == value for key, value in expected.items())
                and len(listing_urls) == max(1, pages)
                and len(rows) == min(ALMG_PAGE_SIZE, total - (number - 1) * ALMG_PAGE_SIZE),
                'ALMG archive pagination differs from retained inventory')
        require(type(coverage['document_count']) is int and coverage['document_count'] == total,
                'ALMG archive document count differs from retained inventory')
        inventory.update((url, row['metadados']['data'], row['url'], row['id']) for row in rows)
        count += len(rows)
    reported = {(row['url'], row['date'], row['pdf_url'], row['id']) for row in editions}
    require(count == len(inventory) == len(editions) and inventory == reported,
            'ALMG archive documents differ from retained inventory')


def camara_documents(listing, query, raw, day):
    require(listing.partition('?')[0] == CAMARA_INDEX and query == {'diaSelecionado': [day]},
            'Câmara index does not establish the claimed day')
    value = decode(raw)
    require(isinstance(value.get('resultado'), list), 'Câmara index does not contain edition rows')
    documents, pages = {}, 0
    for row in value['resultado']:
        require(row['data'] == day and row['pagina'] == 1 and type(row['totalPaginas']) is int
                and row['totalPaginas'] > 0, 'Câmara index contains an unexpected date or page')
        url = public_url(urldefrag(urljoin(listing, row['url'])).url)
        require(urlsplit(url).hostname == 'www.camara.leg.br' and url not in documents,
                'Unexpected or duplicate Câmara PDF')
        documents[url] = digest(url.encode())
        pages += row['totalPaginas']
    require(type(value['quantidadeTotal']) is int and value['quantidadeTotal'] == pages,
            'Câmara published page count differs from index')
    return documents


def portal_documents(root, listing, raw, day):
    from range_supplement_receipt import supplement_documents, supplement_kind

    supplement = supplement_kind(root, listing)
    if supplement:
        return supplement_documents(supplement, listing, raw, day)
    route = urlsplit(listing)
    query = parse_qs(route.query, keep_blank_values=True)
    if root == 'mg-legislative':
        _, rows = almg_page(listing, raw)
        documents = {}
        for row in rows:
            if row['metadados']['data'] != day:
                continue
            url, identifier = public_url(row['url']), row['id']
            require(urlsplit(url).hostname == 'mediaserver.almg.gov.br' and url not in documents
                    and type(identifier) is int and identifier > 0, 'Unexpected or duplicate ALMG PDF identity')
            documents[url] = identifier
        return documents
    if root == 'federal-legislative':
        return camara_documents(listing, query, raw, day)
    if root == 'oversight-directory' and route.hostname == urlsplit(TCE_ORIGIN).hostname:
        return tce_documents(route.path, query, raw, date.fromisoformat(day))
    raise ValueError('Portal edition has no independently supported official index')


def portal_editions(result, receipts, bodies):
    from range_camara_journal_receipt import VIEWER as DCD_VIEWER, verify_camara_edition
    from range_dejt_receipt import COURTS as LABOR_COURTS, verify_edition as verify_dejt
    from range_senado_journal_receipt import is_senado_viewer, verify_senado_full_edition
    from range_supplement_receipt import supplement_kind, supplement_pdf

    inventory, listings = {}, {}
    start, end = result['window']
    root = result['root']['id']
    for edition in result['editions']:
        listing, url = public_url(edition['url']), public_url(edition['pdf_url'])
        day, identity = edition['date'], edition['id']
        valid_identity = (type(identity) is int and identity > 0 or
                          isinstance(identity, str) and re.fullmatch(r'[0-9a-f]{64}', identity))
        require(valid_identity and identity not in inventory, 'Invalid or duplicate portal edition identity')
        require(day == date.fromisoformat(day).isoformat() and start <= day <= end, 'Portal edition is outside its window')
        if root in LABOR_COURTS:
            verify_dejt(edition, result, receipts, bodies)
            inventory[identity] = (url, day)
            continue
        if root == 'federal-legislative' and (listing.partition('?')[0] == DCD_VIEWER or is_senado_viewer(listing)):
            require(listing in receipts, 'Federal journal edition has no retained viewer')
            verify = verify_senado_full_edition if is_senado_viewer(listing) else verify_camara_edition
            verify(edition, receipts, bodies)
            inventory[identity] = (url, day)
            continue
        kind = supplement_kind(root, listing)
        is_pdf = supplement_pdf(kind, url) if kind else urlsplit(url).path.lower().endswith('.pdf') and not urlsplit(url).query
        require(listing in receipts and is_pdf,
                'Portal edition has no retained PDF index')
        if (listing, day) not in listings:
            listings[listing, day] = portal_documents(root, listing, bodies.read(receipts[listing][1]), day)
        require(listings[listing, day].get(url) == identity, 'Portal edition absent from its dated official index')
        inventory[identity] = (url, day)
    return inventory, listings


def tjmg_calendar(coverage, raw, window):
    listing, month = coverage['url'], coverage['month']
    scope = {'administrativo': '2inst|adm', 'editais': 'tjmg|edital'}.get(coverage['caderno'])
    first = date.fromisoformat(month + '-01')
    query = parse_qs(urlsplit(listing).query, encoding='iso-8859-1')
    require(listing.partition('?')[0] == TJMG_INDEX and scope is not None and query == {
        'mes': [str(first.month)], 'ano': [str(first.year)], 'tipoDiario': [scope], 'lista': ['Pesquisar Diários'],
    }, 'TJMG calendar route differs from claimed month or caderno')
    links = PublisherHTML(raw.decode('iso-8859-1').encode()).links
    days = []
    for href in links:
        if not href.startswith('javascript:retornaValores'):
            continue
        match = re.fullmatch(r"javascript:retornaValores\('(\d{2})/(\d{2})/(\d{4})'\)", href)
        require(match, 'TJMG calendar has an invalid edition date link')
        stamp = date.fromisoformat('-'.join(reversed(match.groups()))).isoformat()
        require(stamp.startswith(month + '-') and stamp not in days, 'Unexpected or duplicate TJMG edition date')
        days.append(stamp)
    require(days and coverage['edition_dates'] == sorted(day for day in days if window[0] <= day <= window[1]),
            'Reported TJMG calendar dates differ from the retained listing')


def portal_archive_evidence(result, receipts, bodies, listings, federal_profile=None):
    from range_camara_journal_receipt import (KIND as DCD_CALENDAR, SUPPLEMENTS as DCD_SUPPLEMENTS,
                                             verify_camara_calendar, verify_camara_supplements)
    from range_dejt_receipt import KIND as DEJT_ADMIN, verify_index as verify_dejt_index, verify_trt10_legacy_scope
    from range_senado_journal_receipt import KIND as SENADO_JOURNAL, verify_senado_journal_index
    from range_supplement_receipt import BASF, supplement_kind, supplement_provenance
    from tjmg_archive_evidence import verify_tjmg_consultation

    start, end = result['window']
    root = result['root']['id']
    daily, supplemental, dcd_days = {}, {}, {}
    almg_verified = cmbh_verified = pbh_verified = senate_verified = False
    for coverage in result.get('archive_coverage', []):
        for page in coverage.get('pages', []):
            require(page['url'] in receipts and receipts[page['url']][1] == hex_digest(page['sha256']),
                    'Archive page digest does not match a retained receipt')
        listing_urls = coverage.get('listing_urls', [])
        require(all(url in receipts for url in listing_urls), 'Archive index has no retained receipt')
        if coverage.get('kind') == 'official_gazette_edition_index':
            require(root == 'mg-legislative' and not almg_verified, 'Unexpected or duplicate ALMG archive coverage')
            almg_archive(coverage, result['window'], result['editions'], receipts, bodies)
            almg_verified = True
        if coverage.get('kind') == 'official_gazette_edition_calendar':
            require(root == 'mg-judiciary' and listing_urls == [coverage['url']], 'TJMG calendar has no retained receipt')
            tjmg_calendar(coverage, bodies.read(receipts[coverage['url']][1]), result['window'])
        if coverage.get('kind') == 'official_gazette_html_consultation':
            require(root == 'mg-judiciary', 'Unexpected consultation archive issuer')
            verify_tjmg_consultation(coverage, result, receipts, bodies)
        if coverage.get('kind') == 'cmbh_dom_archive':
            from range_cmbh_receipt import verify_cmbh_archive

            require(root == 'bh-legislative' and not cmbh_verified, 'Unexpected or duplicate CMBH archive issuer')
            verify_cmbh_archive(result, receipts, bodies, dom_inventory)
            cmbh_verified = True
        if coverage.get('kind') == 'pbh-recruitment' and not pbh_verified:
            from range_pbh_recruitment_receipt import verify_pbh_recruitment

            require(root == 'bh-executive', 'Unexpected PBH recruitment archive issuer')
            verify_pbh_recruitment(result, receipts, bodies)
            pbh_verified = True
        if coverage.get('kind') == SENADO_JOURNAL:
            require(not senate_verified, 'Unexpected duplicate Senate journal index')
            verify_senado_journal_index(coverage, result, receipts, bodies)
            senate_verified = True
        if coverage.get('kind') == DCD_CALENDAR:
            day = coverage['date']
            require(root == 'federal-legislative' and start <= day <= end and day not in dcd_days,
                    'Unexpected or duplicate DCD calendar day')
            dcd_days[day] = verify_camara_calendar(coverage, result, receipts, bodies)
            continue
        if coverage.get('kind') == DEJT_ADMIN:
            verify_dejt_index(coverage, root, receipts, bodies)
            continue
        if coverage.get('kind') == 'court_normative_legacy_scope':
            verify_trt10_legacy_scope(coverage, result, receipts, bodies)
            continue
        if coverage.get('kind') == DCD_SUPPLEMENTS:
            require(root == 'federal-legislative', 'Unexpected issuer for the Chamber supplemental inventory')
            verify_camara_supplements(coverage, result, receipts, bodies)
            continue
        if coverage.get('kind') == 'camara_recruitment_index':
            index = 'https://www2.camara.leg.br/transparencia/recursos-humanos/concursos/editais'
            require(root == 'federal-legislative' and coverage['url'] == index
                    and index in receipts and receipts[index][1] == hex_digest(coverage['sha256'])
                    and coverage['window'] == result['window'] and coverage['status'] == 'observed'
                    and any(gap['reason'] == 'camara_recruitment_publication_window_unqualified' for gap in result['gaps']),
                    'Chamber recruitment listing has no retained partial inventory')
            continue
        if 'sha256' not in coverage:
            continue
        day, listing, key = coverage['date'], coverage['url'], hex_digest(coverage['sha256'])
        kind = supplement_kind(root, listing)
        dates = supplemental.setdefault(kind, {}) if kind else daily
        if kind:
            require(kind == coverage.get('kind'), 'Unexpected supplemental archive kind')
            supplement_provenance(kind, result['root_url'], listing, receipts, bodies)
        require(day == date.fromisoformat(day).isoformat() and start <= day <= end and day not in dates
                and listing in receipts and receipts[listing][1] == key,
                'Date index digest does not match a retained receipt')
        if (listing, day) not in listings:
            listings[listing, day] = portal_documents(root, listing, bodies.read(key), day)
        editions = {edition['pdf_url']: edition['id'] for edition in result['editions']
                    if edition['date'] == day and edition['url'] == listing}
        require(editions == listings[listing, day] and coverage['edition_count'] == len(editions),
                'Reported portal editions differ from retained daily inventory')
        dates[day] = listing
    for kind, dates in supplemental.items():
        daily_archive_window(result, dates, kind=kind)
    if root == 'federal-legislative':
        _reconcile_federal_journals(result, senate_verified, dcd_days, federal_profile)
    if federal_profile and BASF not in supplemental:
        daily_archive_window(result, {}, kind=BASF)
    if root == 'bh-legislative' and any(row.get('kind') == 'act' for row in result['publications']):
        require(cmbh_verified, 'CMBH act claims require verified coverage of the municipal Diário')
    if root == 'mg-legislative' and ('archive_coverage' in result or result['editions']):
        require(almg_verified or result['gaps'], 'ALMG archive completion has no retained index')
    if federal_profile or (root in ('federal-legislative', 'oversight-directory')
                           and ('archive_coverage' in result or result['editions'])):
        daily_archive_window(result, daily)


def _reconcile_federal_journals(result, senate_verified, dcd_days, profile):
    from range_camara_journal_receipt import KIND, SUPPLEMENTS, VIEWER
    from range_senado_journal_receipt import JOURNALS, KIND as SENATE, is_senado_viewer

    editions = result['editions']
    dcd_editions = [(row['date'], row['url']) for row in editions
                    if row['url'].partition('?')[0] == VIEWER and ' - Suplemento' not in row['title']]
    require(not any(is_senado_viewer(row['url']) for row in editions) or senate_verified,
            'Senate full PDFs require verified exact journal index coverage')
    require(sorted(dcd_editions) == sorted((day, url) for day, url in dcd_days.items() if url),
            'DCD primary editions differ from the verified date calendar')
    supplemental = [row['url'] for row in editions if row['url'].partition('?')[0] == VIEWER and ' - Suplemento' in row['title']]
    listed = [volume['viewer'] for index in result.get('archive_coverage', ()) if index.get('kind') == SUPPLEMENTS
              for volume in index['volumes'] if volume['state'] == 'listed']
    require(sorted(supplemental) == sorted(listed), 'DCD supplement bodies differ from the verified volume inventory')
    if not profile and not dcd_days:
        return
    start, end = map(date.fromisoformat, result['window'])
    days = {(start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)}
    gaps = [gap for gap in result['gaps'] if gap.get('kind') == KIND]
    if not profile:
        require(dcd_days.keys() | {gap['date'] for gap in gaps} == days,
                'DCD calendar does not account for every requested date')
        return
    scopes = {row['protocol']: row['archive_scope'] for row in profile['supplements']}
    _verify_federal_journal_gaps(result, dcd_days, days, gaps, scopes['camara-journal-calendar'])
    if not senate_verified:
        missing = [gap for gap in result['gaps'] if gap.get('kind') == SENATE]
        expected = {(day, journal) for day in days for journal in JOURNALS}
        require(len(missing) == len(expected) and {(gap['nominal_date'], gap['journal']) for gap in missing} == expected
                and all(gap['stage'] == 'navigation' and gap['scope'] == scopes['senado-journal-index']
                        and gap['url'] == result['root_url'] and gap['reason'] for gap in missing),
                'Senate journal calendars do not account for every requested date and journal')


def _verify_federal_journal_gaps(result, dcd_days, days, gaps, scope):
    from range_camara_journal_receipt import CALENDAR

    missing = [gap['date'] for gap in gaps if gap['stage'] != 'edition_inventory']
    require(len(missing) == len(set(missing)) and dcd_days.keys().isdisjoint(missing)
            and dcd_days.keys() | set(missing) == days, 'DCD calendar does not account for every requested date')
    for gap in gaps:
        stage = gap['stage']
        expected_stage = stage == 'edition_inventory' if gap['date'] in dcd_days else stage in ('calendar', 'navigation')
        require(gap['scope'] == scope and gap['reason'] and expected_stage
                and (gap['url'] == result['root_url'] if stage == 'navigation'
                     else gap['url'].partition('?')[0] == CALENDAR), 'DCD calendar has an unbound acquisition gap')


def daily_archive_window(result, daily, *, kind=None):
    from range_camara_journal_receipt import VIEWER as DCD_VIEWER
    from range_senado_journal_receipt import is_senado_viewer
    from range_supplement_receipt import supplement_kind

    start, end = map(date.fromisoformat, result['window'])
    expected = {(start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)}
    gaps = [gap['date'] for gap in result['gaps'] if 'date' in gap and gap.get('kind') == kind]
    missing = set(gaps)
    require(len(gaps) == len(missing) and daily.keys().isdisjoint(missing) and (daily.keys() | missing) == expected,
            'Portal archive does not account for every requested date')
    require(all(daily.get(edition['date']) == edition['url'] for edition in result['editions']
                if supplement_kind(result['root']['id'], edition['url']) == kind
                and edition['url'].partition('?')[0] != DCD_VIEWER and not is_senado_viewer(edition['url'])),
            'Portal edition does not belong to its verified daily inventory')


def portal_evidence(result, receipts, bodies, attachments, federal_profile=None):
    directory = result.get('directory_coverage')
    if directory is not None:
        url, key = directory['url'], hex_digest(directory['sha256'])
        require(url in receipts and receipts[url][1] == key and len(directory['members']) == result['registry_rows'],
                'Directory coverage does not match its retained receipt or member count')
    inventory, listings = portal_editions(result, receipts, bodies)
    require(set(attachments) <= {url for url, _ in inventory.values()}, 'Portal attachment has no verified edition')
    portal_archive_evidence(result, receipts, bodies, listings, federal_profile)
    return inventory


def stable_item(item, adapter, day, source):
    url, published = public_url(item['url']), item['date']
    require(published == day or adapter == 'portal', 'Publication is assigned to a different checkpoint date')
    if item.get('kind') == 'page_lead':
        evidence = source['attachments'].get(url)
        require(evidence and item['pdf_sha256'] == evidence['pdf_sha256'] and item['page_text_sha256'] == evidence['page_text_sha256']
                and item.get('edition_id') in source['inventory'] and type(item.get('page')) is int and item['page'] > 0,
                'Page lead does not reference its retained edition')
        if adapter == 'portal':
            require(source['inventory'][item['edition_id']] == (url, published) and item['page'] <= evidence['pages'],
                    'Portal page lead does not match its edition PDF, date or page')
        return None
    listing = public_url(item['listing_url'])
    if adapter == 'portal':
        require(listing in source['receipts'], 'Portal candidate has no retained listing')
        return None
    claimed = item['publication_id']
    if adapter == 'dou':
        rows = source['acts'].get(listing, {})
        article = urlsplit(url)
        require(article.hostname == 'www.in.gov.br' and not article.query and article.path.startswith('/web/dou/-/'),
                'Unsafe DOU act identity')
        slug = article.path.removeprefix('/web/dou/-/')
        record = rows.get(slug)
        require(record and re.fullmatch(r'[0-9]+', claimed) and slug.endswith('-' + claimed)
                and record['pubDate'] == date.fromisoformat(day).strftime('%d/%m/%Y'), 'DOU act absent from official section')
    elif adapter == 'dom':
        record = source['acts'].get(listing, {}).get(claimed)
        require(record and url == f'https://dom-web.pbh.gov.br/visualizacao/ato/{claimed}'
                and source['inventory'].get(item['edition_id']) == listing, 'DOM act absent from official edition summary')
    else:
        raise ValueError(f'Unexpected identity claim for {adapter}')
    return (adapter, claimed), {'url': url, 'date': published, 'listing_url': listing}


def _legacy_federal_channels(result, profile, revision):
    from range_camara_journal_receipt import KIND as DCD, VIEWER
    from range_senado_journal_receipt import KIND as SENATE, is_senado_viewer
    from range_supplement_receipt import BASF, supplement_kind

    protocols = {item['protocol'] for item in profile.get('supplements', ())}
    channels = {DCD: 'camara-journal-calendar', SENATE: 'senado-journal-index', BASF: 'senado-basf'}
    claimed = {item.get('kind') for item in [*result.get('archive_coverage', ()), *result['gaps']]}
    require({channels[kind] for kind in claimed & channels.keys()} <= protocols,
            'Legacy federal receipt claims a channel outside its pinned input profile')
    for edition in result['editions']:
        url = edition['url']
        require((url.partition('?')[0] != VIEWER or 'camara-journal-calendar' in protocols)
                and (not is_senado_viewer(url) or revision == '76a2750')
                and (supplement_kind('federal-legislative', url) != BASF or 'senado-basf' in protocols),
                'Legacy federal receipt claims an edition outside its pinned input profile')
    require(all(urlsplit(item['url']).hostname in profile['hosts'] for item in result['requests']),
            'Legacy federal receipt has a request outside its pinned input profile')


def _bound_federal_profile(row, legacy_federal_receipts):
    result = row['result']
    identity = [result['root'], result['root_url']]
    directory = Path(__file__).resolve().parent
    source = directory.parents[3] / 'rebuild/listings/range_sources.json'
    current = decode(source.read_bytes())['profiles']['federal-legislative']
    if row['input_digest'] == digest(canonical([*identity, current, result['day']])):
        version = result.get('archive_receipt_version')
        require(type(version) is int and version == current['archive_receipt_version'],
                'Federal archive receipt version differs from its input profile')
        return current
    require((row['input_digest'], row['receipt_digest']) in legacy_federal_receipts,
            'Federal archive receipt requires an operator-approved legacy digest pair')
    legacy = decode((directory / 'federal_legacy_profiles.json').read_bytes())
    matching = [(revision, profile) for revision, profile in legacy.items()
                if row['input_digest'] == digest(canonical([*identity, profile, result['day']]))]
    require('archive_receipt_version' not in result and len(matching) == 1,
            'Federal archive receipt does not match a reviewed input profile')
    revision, profile = matching[0]
    _legacy_federal_channels(result, profile, revision)
    return None


def checkpoint(row, bodies, *, legacy_federal_receipts=()):
    result = row['result']
    require(hex_digest(row['receipt_digest']) == digest(canonical(result)), 'Checkpoint receipt digest differs')
    hex_digest(row['input_digest'])
    require(type(row['attempt']) is int and row['attempt'] in (1, 2), 'Unknown checkpoint attempt')
    root, day, adapter = result['root'], result['day'], result['adapter']
    require(isinstance(root, dict) and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', root['id'])
            and adapter in PUBLISHERS | {'portal', 'geography'}, 'Unknown checkpoint source')
    start, end = result['window']
    require(day == date.fromisoformat(day).isoformat() and start <= day <= end, 'Invalid checkpoint date')
    root_url = public_url(result['root_url'])
    federal_profile = _bound_federal_profile(row, legacy_federal_receipts) if root['id'] == 'federal-legislative' else None
    receipts, costs = request_evidence(root_url, result['requests'], bodies)
    inventory, acts, complete = publisher_evidence(adapter, day, receipts, bodies, result['gaps'])
    attachments = attachment_evidence(adapter, result.get('attachments', []), receipts, bodies)
    if adapter == 'portal':
        inventory = portal_evidence(result, receipts, bodies, attachments, federal_profile)
    source = {'inventory': inventory, 'acts': acts, 'attachments': attachments, 'receipts': receipts}
    stable = [found for item in result['publications'] if (found := stable_item(item, adapter, day, source))]
    require(len(stable) == len({key for key, _ in stable}), 'Duplicate stable act in checkpoint')
    validate_reported_counts(adapter, result, source, stable, complete)
    state = result['state']
    archive_coverage = result.get('archive_coverage', [])
    archive_evidence = any(entry.get('pages') or entry.get('listing_urls') or entry.get('sha256') for entry in archive_coverage)
    meaningful = result.get('registry_rows') or result['editions'] or result['publications'] or archive_evidence
    expected = ('partial' if meaningful else 'blocked') if result['gaps'] else ('checked' if meaningful else 'empty')
    require(state == expected and (state in ('partial', 'blocked') or receipts), 'Checkpoint state lacks evidence')
    return {'root': root['id'], 'root_url': root_url, 'day': day, 'adapter': adapter, 'state': state,
            'attempt': row['attempt'], 'requests': costs['requests'], 'cache_hits': costs['cached'],
            'retained_response_bytes': costs['retained_response_bytes'], 'gaps': result['gaps'],
            'edition_count': len(result['editions']), 'stable_publications': len(stable),
            'page_leads': sum(item.get('kind') == 'page_lead' for item in result['publications']),
            'rooted_body_count': len(receipts),
            'publisher_listing': 'complete' if complete else 'incomplete' if adapter in PUBLISHERS else None,
            **{key: result[key] for key in ('archive_coverage', 'registry_rows') if key in result}}, stable, source


def publisher_evidence(adapter, day, receipts, bodies, gaps):
    try:
        if adapter == 'dou':
            sections, complete = dou_inventory(day, receipts, bodies)
            acts = {url: {row['urlTitle']: row for row in rows} for url, (_, rows) in sections.items()}
            return {}, acts, complete
        if adapter == 'dom':
            return dom_inventory(day, receipts, bodies)
        if adapter == 'mg-jornal':
            inventory, complete = mg_inventory(day, receipts, bodies)
            return inventory, {}, complete
    except (AttributeError, KeyError, TypeError, ValueError):
        if not gaps:
            raise
    return {}, {}, False


def validate_reported_counts(adapter, result, source, stable, complete):
    if adapter not in PUBLISHERS:
        return
    require(complete or result['gaps'], 'Publisher completion lacks independent inventory evidence')
    if adapter in ('dom', 'mg-jornal'):
        require(set(source['inventory']) == {edition['id'] for edition in result['editions']},
                'Reported editions differ from publisher date inventory')
    if adapter in ('dou', 'dom') and complete and not result['gaps']:
        require(len(stable) == sum(len(rows) for rows in source['acts'].values()),
                'Reported acts differ from publisher inventory')
    if adapter == 'dou':
        require(sum(row['publication_count'] for row in result['editions']) >= len(stable),
                'DOU edition counts disagree with retained acts')


class DatedListing(HTMLParser):
    """Read a link and publication stamp within one publisher-defined component."""

    VOID = set('area base br col embed hr img input link meta param source track wbr'.split())

    def __init__(self, raw):
        super().__init__()
        self.stack, self.components = [], []
        self.current, self.link = None, None
        self.feed(raw.decode('utf-8'))
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag in self.VOID:
            return
        self.stack.append(tag)
        if self.current is None and tag in ('div', 'article', 'li'):
            classes = set(attrs.get('class', '').split())
            format = self.component_format(classes, attrs)
            if format:
                self.current = {'format': format, 'level': len(self.stack), 'text': [], 'times': [], 'links': []}
        if self.current is None:
            return
        if tag == 'time':
            self.current['times'].append((attrs.get('itemprop'), attrs.get('datetime', '')))
        if tag == 'a' and attrs.get('href'):
            self.link = {'href': attrs['href'], 'id': attrs.get('data-id'), 'title': attrs.get('data-title'), 'text': []}
            self.current['links'].append(self.link)

    @staticmethod
    def component_format(classes, attrs):
        if 'docman_document' in classes and attrs.get('itemtype', '').endswith('/CreativeWork'):
            return 'docman'
        if {'paragraph', 'paragraph--type--texto-data'} <= classes:
            return 'fgv'
        if 'files-horizontal' in classes:
            return 'emater'
        return None

    def handle_endtag(self, tag):
        if tag not in self.stack:
            return
        level = len(self.stack) - self.stack[::-1].index(tag)
        if 'a' in self.stack[level - 1:]:
            self.link = None
        del self.stack[level - 1:]
        if self.current is not None and self.current['level'] >= level:
            self.components.append(self.current)
            self.current = None

    def handle_data(self, text):
        if self.current is not None and not {'style', 'script'} & set(self.stack):
            self.current['text'].append(text)
            if self.link is not None:
                self.link['text'].append(text)

    def proof(self, listing, url, title, stamp):
        proofs = []
        for row in self.components:
            provider = row['format']
            if dated_component(row) != stamp:
                continue
            links = [link for link in row['links'] if urljoin(listing, link['href']) == url
                     and title in (clean(link['text']), clean([link['title'] or '']))]
            if not links:
                continue
            native = {link['id'] for link in row['links'] if link['id']}
            if provider == 'docman' and (len(native) != 1 or any(set([link['id']]) != native for link in links)):
                continue
            proofs.append({'format': provider, 'provider_id': next(iter(native)) if provider == 'docman' else None,
                           'title': title, 'text': clean(row['text'])})
        return proofs[0] if len(proofs) == 1 else None


def clean(parts):
    return ' '.join(' '.join(parts).split())


def dated_component(row):
    provider, times = row['format'], row['times']
    if provider == 'emater':
        stamps = re.findall(r'\b\d{2}/\d{2}/\d{4}\b', clean(row['text']))
        values = {'-'.join(reversed(stamp.split('/'))) for stamp in stamps}
    else:
        property_name = 'datePublished' if provider == 'docman' else None
        values = {value[:10] for itemprop, value in times if itemprop == property_name}
    if len(values) != 1:
        return None
    try:
        return date.fromisoformat(next(iter(values))).isoformat()
    except ValueError:
        return None


def handoff_evidence(paths, window):
    verified = {}
    for path in paths:
        rows = [row for row in read_lines(path) if row.get('candidate_kind') == 'attachment']
        bodies = Bodies(path.parent / 'blobs')
        parsed = {}
        for row in rows:
            day, url, listing = row['publication_date'], public_url(row['official_url']), public_url(row['listing_url'])
            date.fromisoformat(day)
            require(window[0] <= day <= window[1], 'Handoff publication is outside the acquisition window')
            sha = bodies.check(row['listing_sha256'])
            if sha not in parsed:
                raw = bodies.read(sha)
                parsed[sha] = (PublisherHTML(raw).links, DatedListing(raw))
            links, listing_parser = parsed[sha]
            require(url in {urljoin(listing, href) for href in links}, 'Handoff candidate link is absent from retained listing')
            proof = listing_parser.proof(listing, url, clean([row['title']]), day)
            checked = []
            for attachment in row['attachments']:
                public_url(attachment['url'])
                require(attachment['status'] == 'acquired', 'Unexpected handoff attachment state')
                raw = bodies.read(attachment['sha256'])
                require(raw.startswith(b'%PDF-') and b'%%EOF' in raw[-1024:], 'Handoff attachment is not a complete PDF')
                checked.append(attachment['sha256'])
            require(row.get('attachment_sha256') is None or row['attachment_sha256'] in checked,
                    'Handoff PDF digest differs from retained attachments')
            evidence = {'url': url, 'date': day, 'listing_url': listing, 'listing_sha256': sha,
                        'listing_row': row['listing_row'], 'pdf_sha256': checked, 'download_status': row['download_status'],
                        'lane': row['lane'], 'access_status': row.get('access_status'), 'dated_listing': proof}
            identity = hex_digest(row['publication_id'])
            require(identity not in verified or verified[identity] == evidence, 'Conflicting handoff publication identity')
            verified[identity] = evidence
    return verified


def historical_matches(stable, handoffs, mg_pages):
    from blind_week import HERE, KEY, evaluate, json_lines, read_json

    case = HERE.parent / 'evidence' / 'c-blind-week'
    archived = evaluate(case / 'acquisition', case / 'evaluation')['expected']
    aliases_by_id = {row['id']: {alias['url'] for alias in row['identifiers'] if not alias['locator_required']}
                     for row in read_json(KEY)['publications']}
    old = json_lines(case / 'acquisition' / 'candidates.jsonl')
    recovered = historical_handoff(HERE.parent / 'evidence', handoffs)
    archived_pdfs = {}
    results = []
    for row in archived:
        identity = row['id']
        dates = {(alias, row['date']) for alias in aliases_by_id[identity]}
        mg_matches = []
        for line in [*row['matched_lines'], *([row['review_line']] if 'review_line' in row else [])]:
            candidate = old[line - 1]
            if candidate['candidate_kind'] == 'act':
                dates.add((candidate['official_url'], candidate['publication_date']))
            elif candidate['lane'] == 'mg_state':
                key = candidate['evidence_sha256']
                if key not in archived_pdfs:
                    blob = case / 'acquisition' / 'blobs' / (key + '.gz')
                    archived_pdfs[key] = digest(archive_pdf(gzip.decompress(blob.read_bytes())))
                page_key = (candidate['publication_date'], int(candidate['exact_id']), candidate['page'], archived_pdfs[key])
                if page_key in mg_pages:
                    mg_matches.append(mg_pages[page_key])
        matches = [evidence for evidence in stable.values() if (evidence['url'], evidence['date']) in dates] + mg_matches
        if identity in recovered:
            matches.append(recovered[identity])
        results.append({'id': identity, 'lane': row['lane'], 'historical_status': row['reviewed_status'],
                        'status': 'verified' if matches else 'unverified', 'evidence': matches})
    return {'archive_reviewed_found': sum(row['reviewed_status'] != 'missed' for row in archived),
            'expected': len(results), 'verified': sum(row['status'] == 'verified' for row in results),
            'by_lane': dict(Counter(row['lane'] for row in results if row['status'] == 'verified')),
            'original_misses': sum(row['reviewed_status'] == 'missed' for row in archived),
            'original_misses_verified': sum(row['historical_status'] == 'missed' and row['status'] == 'verified' for row in results),
            'publications': results}


def historical_handoff(directory, candidates):
    if not candidates:
        return {}
    institutional = decode((directory / 'c-inb-ufmg-discovery' / 'receipt.json').read_bytes())['candidates']
    attachments = decode((directory / 'c-handoff-discovery' / 'receipt.json').read_bytes())['reports'][0]['documents']
    recognized = {}
    for key, approved in _historical_handoff_ids(institutional, attachments):
        for evidence in candidates.values():
            matched = historical_handoff_match(approved, evidence)
            if matched:
                recognized[key] = matched
                break
    return recognized


def historical_handoff_match(approved, evidence):
    proof = evidence['dated_listing']
    lane = approved.get('lane') or approved['notice_locator']['lane']
    if (proof is None or evidence['lane'] != lane or evidence['date'] != approved['publication_date']
            or proof['title'] != clean([approved['title']])):
        return None
    originals = {(origin['listing_url'], origin['official_url']) for origin in approved.get('listing_origins', [approved])}
    if (evidence['listing_url'], evidence['url']) not in originals:
        return None
    host = urlsplit(evidence['listing_url']).hostname
    format = {'www.icb.ufmg.br': 'docman', 'conhecimento.fgv.br': 'fgv', 'www.emater.mg.gov.br': 'emater'}.get(host)
    if proof['format'] != format:
        return None
    if format == 'docman' and (approved['provider_site'] != f'https://{host}'
                               or approved['provider_id'] != {'protocol': 'docman', 'id': proof['provider_id']}):
        return None
    pdfs = {file['sha256'] for file in approved['attachments'] if file['status'] == 'acquired'}
    if pdfs:
        if evidence['download_status'] != 'acquired' or not pdfs <= set(evidence['pdf_sha256']):
            return None
        return {**evidence, 'verification': 'dated_listing_and_matching_pdf', 'pdf_sha256': sorted(pdfs)}
    if approved.get('access_status') == 'restricted_listing_only' and evidence['access_status'] != 'restricted_listing_only':
        return None
    return {**evidence, 'verification': 'dated_listing_only', 'pdf_sha256': []}


def _historical_handoff_ids(institutional, attachments):
    labels = {'COMUNICADO': 'inb-extension-notice',
              'Resultado definitivo da análise dos pedidos de isenção da taxa de inscrição (candidatos indeferidos)': 'inb-isencao-denied',
              'Resultado definitivo da análise dos pedidos de isenção da taxa de inscrição (candidatos deferidos)': 'inb-isencao-granted',
              'Respostas aos recursos contra o resultado preliminar da análise dos pedidos de isenção da taxa de inscrição': 'inb-isencao-appeal-response',
              'Cronograma Edital 1631/2026 - Anatomia Vegetal': 'ufmg-1631-1700',
              'Lista dos aprovados Prova Escrita - Edital 1631/2026': 'ufmg-1631-1705',
              'Lista Preliminar - Pedidos de Reserva de Vagas - Negros (Pretos e Pardos) e PcDs': 'emater-01-2026-reserva-preliminar',
              'Lista Preliminar dos Pedidos de Condição Especial para Realização das Provas': 'emater-01-2026-condicao-especial-preliminar',
              'Lista Preliminar das Inscrições Deferidas': 'emater-01-2026-inscricoes-preliminar'}
    return [(labels[row['title']], row) for row in [*institutional, *attachments] if row['title'] in labels]


def assess(checkpoints, bodies, *, handoff=(), roots=None, historical=False, legacy_federal_receipts=()):
    """Return validated source-day receipts, stable acts and optional sealed historical comparison."""
    legacy_federal_receipts = frozenset((hex_digest(source), hex_digest(receipt))
                                         for source, receipt in legacy_federal_receipts)
    rows = read_lines(checkpoints)
    require(rows, 'Range export contains no completed checkpoints')
    run_id = hex_digest(rows[0]['run_id'])
    window = tuple(rows[0]['result']['window'])
    start, end = map(date.fromisoformat, window)
    require(0 <= (end - start).days < 366, 'Invalid receipt date range')
    bodies, by_task, stable = Bodies(bodies), {}, {}
    observed_roots, mg_pages = {}, {}
    for row in rows:
        require(row['run_id'] == run_id and tuple(row['result']['window']) == window, 'Mixed observations in range export')
        report, candidates, _ = checkpoint(row, bodies, legacy_federal_receipts=legacy_federal_receipts)
        key = report['root'], report['day']
        require(key not in by_task, 'Duplicate source-day checkpoint')
        scope = (report['root_url'], report['adapter'])
        require(observed_roots.setdefault(report['root'], scope) == scope, 'Source root changed between checkpoints')
        by_task[key] = report
        for identity, candidate in candidates:
            require(stable.setdefault(identity, candidate) == candidate, 'Stable publisher identity has conflicting evidence')
        if historical and report['adapter'] == 'mg-jornal':
            for candidate in row['result']['publications']:
                key = (report['day'], candidate['edition_id'], candidate['page'], candidate['pdf_sha256'])
                mg_pages[key] = {field: candidate[field] for field in ('url', 'date', 'edition_id', 'page', 'pdf_sha256')}
    read_roots = expected_roots(roots, observed_roots)
    fill_pending(by_task, read_roots, start, end)
    handoffs = handoff_evidence(handoff, window)
    result = {'run_id': run_id, 'window': list(window), 'source_days': list(by_task.values()),
              'states': dict(Counter(report['state'] for report in by_task.values())),
              'stable_publications': dict(Counter(key[0] for key in stable)),
              'handoff_candidates_with_retained_listing': len(handoffs),
              'handoff_candidates_with_retained_pdf': sum(bool(evidence['pdf_sha256']) for evidence in handoffs.values()),
              'retained_body_files_verified': len(bodies.sizes),
              'checkpoints_sha256': digest(checkpoints.read_bytes()), 'publisher_days': publisher_days(by_task)}
    if historical:
        require(window == HISTORICAL_WINDOW, 'Historical labels apply only to November 9–15, 2026')
        result['historical_comparison'] = historical_matches(stable, handoffs, mg_pages)
    return result


def expected_roots(path, observed):
    if path is None:
        return observed
    publishers = {'federal-publication-discovery': 'dou', 'mg-publication': 'mg-jornal', 'bh-publication': 'dom'}
    rows = decode(path.read_bytes())['roots']
    result = {row['id']: (public_url(row['url']), publishers.get(row['id'],
              'geography' if row['kind'] == 'geographic_directory' else 'portal')) for row in rows}
    require(len(result) == len(rows) and all(result.get(root) == values for root, values in observed.items()),
            'Checkpoint root differs from the independent registry')
    return result


def fill_pending(tasks, roots, start, end):
    for index in range((end - start).days + 1):
        day = (start + timedelta(days=index)).isoformat()
        for root, (url, adapter) in roots.items():
            if index == 0 or adapter in PUBLISHERS:
                tasks.setdefault((root, day), {'root': root, 'root_url': url, 'adapter': adapter, 'day': day, 'state': 'pending'})


def publisher_days(tasks):
    days = defaultdict(dict)
    for (_, day), row in sorted(tasks.items()):
        adapter = row['adapter']
        if adapter in PUBLISHERS:
            days[day][adapter] = {key: row.get(key) for key in ('state', 'publisher_listing', 'edition_count', 'stable_publications', 'page_leads')}
    return dict(days)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoints', type=Path)
    parser.add_argument('--bodies', type=Path, help='defaults to the bodies directory beside checkpoints.jsonl')
    parser.add_argument('--roots', type=Path, help='independently supplied registry for unobserved roots')
    parser.add_argument('--handoff', type=Path, action='append', default=[], help='candidate JSONL with a sibling blobs directory')
    parser.add_argument('--historical', action='store_true', help='compare only the November 9–15 historical identities')
    parser.add_argument('--legacy-federal-receipt', action='append', default=[], metavar='INPUT_SHA256:RECEIPT_SHA256',
                        help='trust one federal input and receipt pair from a separate sealed archive')
    args = parser.parse_args()
    try:
        result = assess(args.checkpoints, args.bodies or args.checkpoints.parent / 'bodies',
                        handoff=args.handoff, roots=args.roots, historical=args.historical,
                        legacy_federal_receipts=[pair.split(':') for pair in args.legacy_federal_receipt])
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(1, f'Range receipt rejected: {error}\n')
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
