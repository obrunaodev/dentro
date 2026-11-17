"""Independently check retained BASF and TCU publication inventories and provenance."""
from datetime import date
from hashlib import sha256
from html.parser import HTMLParser
import re
from urllib.parse import parse_qs, urljoin, urlsplit, urlunsplit


BASF = 'senado_basf_calendar'
TCU = 'tcu_bulletin_calendar'
SENATE_HOME = 'https://www.senado.leg.br/'
SENATE_LANDING = 'https://www12.senado.leg.br/hpsenado'
SENATE_FAQ = 'https://www12.senado.leg.br/perguntas-frequentes'
BASF_ENTRY = SENATE_HOME + 'transparencia/gestgov/basf.asp'
BASF_JS = SENATE_HOME + 'transparencia/js/funcoes_basf.js'
BASF_PATH = '/transparencia/adm/basf/procuraBAP.asp'
TCU_LEGACY = 'https://www.tcu.gov.br/'
TCU_HOME = 'https://portal.tcu.gov.br/'
TCU_ENTRY = TCU_HOME + 'btcu'
TCU_FILTERS = ('dataPublicacaoInicial', 'dataPublicacaoFinal')


def _require(condition, detail):
    if not condition:
        raise ValueError(detail)


class _Markup(HTMLParser):
    def __init__(self, raw):
        super().__init__()
        self.stack, self.tags = [], []
        self.feed(raw.decode('utf-8', errors='replace'))
        self.close()

    def handle_starttag(self, name, pairs):
        _require(len(self.tags) < 20000 and len(self.stack) < 80, 'Supplement markup exceeds limits')
        attrs = dict(pairs)
        ambiguous = {key for key, value in pairs if attrs[key] != value}
        item = (name, attrs, [], tuple(self.stack), ambiguous)
        self.tags.append(item)
        if name not in ('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'):
            self.stack.append(len(self.tags) - 1)

    def handle_endtag(self, name):
        for depth in range(len(self.stack) - 1, -1, -1):
            if self.tags[self.stack[depth]][0] == name:
                del self.stack[depth:]
                break

    def handle_data(self, text):
        if not self.stack or self.tags[self.stack[-1]][0] in ('script', 'style'):
            return
        for index in self.stack:
            self.tags[index][2].append(text)

    def find(self, name=None, *, inside=None, **attrs):
        return [index for index, (tag, actual, _, ancestors, ambiguous) in enumerate(self.tags)
                if (name is None or tag == name) and (inside is None or inside in ancestors)
                and not set(attrs) & ambiguous and all(actual.get(k) == v for k, v in attrs.items())]

    def one(self, name, *, inside=None, **attrs):
        matches = self.find(name, inside=inside, **attrs)
        _require(len(matches) == 1, f'Ambiguous supplement {name} markup')
        return matches[0]

    def text(self, index):
        return ' '.join(' '.join(self.tags[index][2]).split())

    def attr(self, index, key):
        _, attrs, _, _, ambiguous = self.tags[index]
        _require(key not in ambiguous, 'Ambiguous supplement markup attribute')
        return attrs.get(key)


def _linked_url(value, base):
    if not value:
        return None
    parsed = urlsplit(urljoin(base, value))
    if parsed.scheme not in ('http', 'https') or parsed.netloc != parsed.hostname:
        return None
    return urlunsplit(('https', parsed.netloc, parsed.path or '/', parsed.query, ''))


def supplement_kind(root_id, listing):
    """Return the reviewed supplement kind for the root and official listing route."""
    base = listing.partition('?')[0]
    if root_id == 'federal-legislative' and base == SENATE_HOME.rstrip('/') + BASF_PATH:
        return BASF
    if root_id == 'oversight-directory' and base == TCU_ENTRY:
        return TCU
    return None


def supplement_pdf(kind, url):
    """Recognize a document URL on the exact PDF delivery route for this supplement."""
    if kind == BASF:
        pattern = r'https://www[.]senado[.]leg[.]br/transparencia/SECRH/BASF/[0-9]{4}/[0-9]{2}[a-z]{3}/Bap[0-9]+_[0-9]+[.]pdf'
        return re.fullmatch(pattern, url, re.I) is not None
    return kind == TCU and re.fullmatch(r'https://btcu[.]apps[.]tcu[.]gov[.]br/api/obterDocumentoPdf/[0-9]{1,20}', url) is not None


def _basf_urls(markup, day, listing):
    kinds = ('zeroBASF', 'umBASF', 'variosBASFs')
    selected = [(kind, index) for kind in kinds for index in markup.find('div', id=kind)]
    _require(len(selected) == 1 and not markup.tags[selected[0][1]][3], 'Invalid BASF response envelope')
    kind, container = selected[0]
    frames = markup.find('iframe', inside=container)
    handlers = [index for index in markup.find(inside=container) if markup.attr(index, 'onclick') is not None]
    _require(not markup.find('a', inside=container), 'Unexpected BASF response anchor')
    if kind == 'zeroBASF':
        _require(markup.text(container) == 'Não encontrado boletim para a data informada.'
                 and not frames and not handlers, 'BASF empty response contradicts its contents')
        return []
    _require(len(frames) == 1, 'BASF document frame missing or repeated')
    if kind == 'umBASF':
        _require(not handlers, 'BASF single-document response contains an edition menu')
        return [_linked_url(markup.attr(frames[0], 'src'), listing)]
    _require(markup.attr(frames[0], 'id') == 'mostraBASF' and markup.attr(frames[0], 'src') is None
             and 2 <= len(handlers) <= 100, 'BASF edition menu is incomplete')
    urls = []
    for index in handlers:
        handler = re.fullmatch(r"selecionaBASF\('([^']+)'\);?", markup.attr(index, 'onclick'))
        title = re.fullmatch(r'n[º°]: (\d+) - Seção (\d+)(?: - \d+ª edição)? de (\d{2}/\d{2}/\d{4})', markup.text(index))
        _require(markup.tags[index][0] == 'span' and handler and title and title.group(3) == day.strftime('%d/%m/%Y')
                 and handler.group(1).lower().endswith(f'/bap{title.group(1)}_{title.group(2)}.pdf'),
                 'BASF menu document contradicts its label or requested date')
        urls.append(_linked_url(handler.group(1), listing))
    return urls


def _tcu_urls(markup, day, listing):
    article = markup.one('article')
    for name in ('startDate', 'endDate'):
        field = markup.one('input', inside=article, id=name)
        _require(markup.attr(field, 'type') == 'date' and markup.attr(field, 'value') == day.isoformat(),
                 'TCU filter does not echo the requested date')
    empty = markup.text(article).count('Nenhum resultado encontrado.')
    tables = markup.find('table', inside=article, **{'data-slot': 'table'})
    if not tables and empty == 1:
        return []
    _require(len(tables) == 1 and not empty, 'Invalid TCU result envelope')
    table = tables[0]
    _require([markup.text(index) for index in markup.find('th', inside=table)] ==
             ['Caderno', 'Edição Nº', 'Data de Publicação', 'Assunto'], 'TCU result table has unexpected columns')
    rows = markup.find('tr', inside=markup.one('tbody', inside=table))
    page = markup.one('input', inside=article, id='header')
    counter = f'1 - {len(rows)} de {len(rows)}'
    _require(1 <= len(rows) <= 50 and all(markup.attr(page, key) == '1' for key in ('min', 'max', 'value'))
             and any(markup.text(index) == counter for index in markup.find('p', inside=article)),
             'TCU result page does not contain the whole date inventory')
    urls = []
    for row in rows:
        cells = markup.find('td', inside=row)
        _require(len(cells) == 4 and markup.text(cells[2]) == day.strftime('%d/%m/%Y'),
                 'TCU publication date differs from the requested day')
        link = markup.one('a', inside=cells[1])
        _require(1 <= len(markup.text(cells[0])) <= 100 and re.fullmatch(rf'[0-9]+/{day.year}', markup.text(link)),
                 'TCU edition title is unqualified')
        urls.append(_linked_url(markup.attr(link, 'href'), listing))
    return urls


def supplement_documents(kind, listing, raw, day):
    """Return PDF URL identities directly from one retained, exact-date source listing."""
    stamp = date.fromisoformat(day)
    query = parse_qs(urlsplit(listing).query, keep_blank_values=True)
    if kind == BASF:
        _require(supplement_kind('federal-legislative', listing) == kind and query == {'datep': [stamp.strftime('%d/%m/%Y')]},
                 'BASF listing URL does not identify the requested date')
        urls = _basf_urls(_Markup(raw), stamp, listing)
        month = ('jan fev mar abr mai jun jul ago set out nov dez'.split())[stamp.month - 1]
        _require(all(url and f'/BASF/{stamp.year}/{stamp.month:02d}{month}/'.lower() in url.lower() for url in urls),
                 'BASF PDF path does not agree with the listing month')
    else:
        _require(kind == TCU and supplement_kind('oversight-directory', listing) == kind
                 and query == {name: [day] for name in TCU_FILTERS}, 'TCU listing URL does not identify the requested date')
        urls = _tcu_urls(_Markup(raw), stamp, listing)
    _require(all(url and supplement_pdf(kind, url) for url in urls) and len(urls) == len(set(urls)),
             'Unexpected or duplicate supplemental publication PDF')
    return {url: sha256(url.encode()).hexdigest() for url in urls}


def _receipt(url, parent, receipts, bodies):
    _require(url in receipts and receipts[url][0] == parent, f'Missing supplemental source edge to {url}')
    return bodies.read(receipts[url][1])


def _advertises(raw, parent, tag, attr, target):
    markup = _Markup(raw)
    return any(_linked_url(markup.attr(index, attr), parent) == target for index in markup.find(tag))


def supplement_provenance(kind, root_url, listing, receipts, bodies):
    """Verify that retained official pages and scripts actually advertised the acquired listing."""
    if kind == BASF:
        edges = [(root_url, None, 'a', 'href', SENATE_HOME),
                 (SENATE_LANDING, SENATE_HOME, 'a', 'href', SENATE_FAQ),
                 (SENATE_FAQ, SENATE_LANDING, 'a', 'href', BASF_ENTRY),
                 (BASF_ENTRY, SENATE_FAQ, 'script', 'src', BASF_JS)]
        script = _receipt(BASF_JS, BASF_ENTRY, receipts, bodies)
        _require(BASF_PATH.encode() in script and b"'datep='" in script, 'BASF script does not declare the date query')
        _receipt(listing, BASF_JS, receipts, bodies)
    else:
        _require(kind == TCU and listing in receipts, 'Unknown supplemental publication source')
        script_url = receipts[listing][0]
        _require(script_url and re.fullmatch(r'https://portal[.]tcu[.]gov[.]br/_next/static/chunks/[A-Za-z0-9_.~-]+[.]js', script_url),
                 'TCU listing lacks its official filter script')
        edges = [(root_url, None, 'a', 'href', TCU_LEGACY), (TCU_HOME, TCU_LEGACY, 'a', 'href', TCU_ENTRY),
                 (TCU_ENTRY, TCU_HOME, 'script', 'src', script_url)]
        legacy = _receipt(TCU_LEGACY, root_url, receipts, bodies)
        match = re.search(rb"document[.]location[.]href\s*=\s*['\"]([^'\"]+)['\"]", legacy)
        _require(match and _linked_url(match.group(1).decode('ascii'), TCU_LEGACY) == TCU_HOME,
                 'TCU legacy endpoint does not identify its portal')
        script = _receipt(script_url, TCU_ENTRY, receipts, bodies)
        _require(all(f'.set("{name}",'.encode() in script for name in TCU_FILTERS), 'TCU script does not declare the date filters')
    for url, parent, tag, attr, target in edges:
        raw = _receipt(url, parent, receipts, bodies)
        _require(_advertises(raw, url, tag, attr, target), f'Official page does not advertise {target}')
