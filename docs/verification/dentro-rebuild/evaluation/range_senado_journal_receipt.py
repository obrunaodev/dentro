"""Independently reconcile DSF/DCN index-only evidence and explicit body gaps."""
from calendar import Calendar
from datetime import date, timedelta
from html.parser import HTMLParser
import re
import shutil
import subprocess
from types import SimpleNamespace
from urllib.parse import parse_qs, urljoin, urlsplit

from range_receipt import PublisherHTML, decode, require


KIND = 'senado_journal_index'
SENATE = 'https://www.senado.leg.br/'
HOME = 'https://www12.senado.leg.br/hpsenado'
ENTRY = 'https://legis.senado.leg.br/diarios/ver'
CALENDAR = urljoin(ENTRY, 'resources/calendario-html')
PDF_ENDPOINT = urljoin(ENTRY, 'BuscaPaginasDiario')
DAY = 'sf-calendario--dia'
AVAILABLE = DAY + '--caderno-disponivel'
SUPPLEMENT = DAY + '--suplemento'
JOURNALS = {'DSF': 'senado', 'DCN': 'congresso'}


class JournalHTML(HTMLParser):
    def __init__(self, raw):
        super().__init__()
        self.inputs, self.scripts, self.cells, self.anchors = [], [], [], []
        self.has_script = False
        self.cell = None
        self.feed(raw.decode())
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == 'input':
            self.inputs.append(attrs)
        elif tag == 'script':
            self.has_script = True
            self.scripts.extend(value for key, value in attrs if key == 'src')
        elif tag == 'a':
            self.anchors.append(attrs)
        if tag == 'td':
            require(self.cell is None, 'Nested Senate calendar cells')
            self.cell = SimpleNamespace(attrs=attrs, nodes=[], text=[])
        elif self.cell is not None:
            self.cell.nodes.append((tag, attrs))

    def handle_endtag(self, tag):
        if tag == 'td' and self.cell is not None:
            self.cells.append(self.cell)
            self.cell = None

    def handle_data(self, text):
        if self.cell is not None:
            self.cell.text.append(text)


def _root_chain(result, coverage, receipts, bodies):
    root = result['root_url']
    require(result['root']['id'] == 'federal-legislative' and coverage['url'] == ENTRY
            and ENTRY in receipts and receipts[ENTRY][0] == HOME and HOME in receipts and receipts[HOME][0] == SENATE,
            'Senate journal index has no qualified institutional chain')
    require(any(request['url'] == SENATE and request['parent'] == root and request['status'] in (301, 302, 303, 307, 308)
                for request in result['requests']), 'Senate homepage redirect has no retained route')
    for parent, child in ((root, SENATE), (HOME, ENTRY)):
        links = PublisherHTML(bodies.read(receipts[parent][1])).links
        targets = {urljoin(parent, href).replace('http://', 'https://', 1).rstrip('/') for href in links}
        require(child.rstrip('/') in targets, 'Official journal route absent from its retained parent')
    return JournalHTML(bodies.read(receipts[ENTRY][1]))


def _filter(markup, identifier):
    fields = [attrs for attrs in markup.inputs if ('id', 'option_calendario_' + identifier) in attrs]
    require(len(fields) == 1, 'Missing or ambiguous Senate publication filter')
    attrs = dict(fields[0])
    require(len(attrs) == len(fields[0]) and attrs.get('type') == 'radio'
            and re.fullmatch(r'[1-9][0-9]*', attrs.get('value', '')), 'Invalid Senate publication filter')
    return attrs['value']


def _script(markup, name, declaration, receipts, bodies):
    paths = [urljoin(ENTRY, path) for path in markup.scripts if re.fullmatch(rf'/diarios/js/{name}-[a-f0-9]{{32}}\.js', path)]
    require(len(paths) == 1 and paths[0] in receipts and receipts[paths[0]][0] == ENTRY,
            'Senate journal script is absent or not bound to the viewer')
    require(declaration in bodies.read(receipts[paths[0]][1]), 'Senate journal script does not declare the reported route')
    return paths[0]


def _calendar_primary(raw, stamp):
    markup = JournalHTML(raw)
    require(not markup.has_script, 'Senate calendar contains unreviewed scripts')
    cells = markup.cells
    dates = list(Calendar(firstweekday=6).itermonthdays(stamp.year, stamp.month))
    require(len(cells) == len(dates), 'Senate calendar grid differs from the reported month')
    cell = cells[dates.index(stamp.day)]
    classes = set(dict(cell.attrs).get('class', '').split())
    require(' '.join(' '.join(cell.text).split()) == str(stamp.day) and len(cell.attrs) == 1 and cell.attrs[0][0] == 'class',
            'Senate calendar cell is not the reported issue date')
    if classes == {DAY} and not cell.nodes:
        return None, False
    nodes = cell.nodes[1:] if cell.nodes[:1] == [('div', [])] else cell.nodes
    require(classes in ({DAY, AVAILABLE}, {DAY, AVAILABLE, SUPPLEMENT}) and len(nodes) == 1 and nodes[0][0] == 'a'
            and len(nodes[0][1]) == 1 and nodes[0][1][0][0] == 'href', 'Senate calendar issue link is ambiguous')
    match = re.fullmatch(r'/diarios/ver/([1-9][0-9]{0,8})', nodes[0][1][0][1])
    require(match, 'Senate calendar has an invalid domestic edition link')
    return int(match[1]), SUPPLEMENT in classes


def _edition_metadata(edition, key, parent, receipts, bodies):
    journal, day, identifier = key
    viewer = ENTRY + '/' + str(identifier)
    require(edition['url'] == viewer and receipts.get(viewer) == (parent, edition['sha256']),
            'Senate edition lacks exact parent or retained viewer')
    raw = bodies.read(edition['sha256'])
    found = re.findall(rb'(?m)^\s*var diario = (\{[^\r\n]*\});\s*$', raw)
    require(len(found) == 1, 'Senate issue viewer has no unique reported edition metadata')
    data = decode(found[0])
    caderno, pagination = data['caderno'], data['paginacao']
    require((caderno['sglVeiculo'], caderno['dataDiario'], caderno['codigo']) == (journal, day + 'T00:00:00', identifier)
            and data['codigoCadernoPrincipal'] == edition['primary_id']
            and (caderno['numero'], caderno['dataPublicacao'], caderno['qtdPaginas'], caderno['qtdBytesArquivo'])
            == (edition['number'], edition['source_publication_timestamp'], edition['edition_pages'], edition['edition_bytes'])
            and (pagination['sequenciaSumarioInicio'], pagination['sequenciaSumarioFim'], pagination['limitePaginasDownload'])
            == (edition['summary_first_page'], edition['summary_last_page'], edition['publisher_slice_limit'])
            and data['tituloLongo'] == edition['title'] and caderno['emElaboracao'] is False,
            'Senate edition identity differs from its retained viewer')
    supplements = [item['codigo'] for item in data['suplementos']]
    if supplements and edition['primary_id'] is None:
        hrefs = [[href for name, href in attrs if name == 'href'] for attrs in JournalHTML(raw).anchors]
        for code in supplements:
            target = f'/diarios/ver/{code}'
            require([links for links in hrefs if target in links] == [[target]],
                    'Senate edition supplement is not a unique published link')
    return supplements


def _verify_summary(edition, key, gaps, receipts, bodies):
    summary = edition.get('summary')
    if summary is None:
        require(key in gaps, 'Senate issue has no summary or explicit summary gap')
        return
    require(key not in gaps, 'Senate issue summary contradicts its explicit gap')
    first, last = edition['summary_first_page'], edition['summary_last_page']
    expected = {'codDiario': [str(edition['id'])], 'seqPaginaInicial': [str(first)]}
    if first != last:
        expected['seqPaginaFinal'] = [str(last)]
    url = summary['url']
    require(url.partition('?')[0] == PDF_ENDPOINT and parse_qs(urlsplit(url).query, keep_blank_values=True) == expected
            and receipts.get(url) == (edition['url'], summary['sha256']) and summary['pages'] == last - first + 1
            and 1 <= summary['pages'] <= 20 and 0 < summary['bytes'] <= 12 * 1024 * 1024,
            'Senate summary range or retained source differs')
    raw = bodies.read(summary['sha256'])
    require(len(raw) == summary['bytes'] and raw.startswith(b'%PDF-') and b'%%EOF' in raw[-1024:],
            'Senate summary is not a complete retained PDF envelope')
    tool = shutil.which('pdfinfo')
    require(tool is not None, 'pdfinfo required to independently verify Senate summary slices')
    check = subprocess.run([tool, str(bodies.directory / summary['sha256'])], capture_output=True, timeout=15, check=False)
    require(check.returncode == 0 and not check.stderr
            and re.findall(rb'(?m)^Pages:\s+([0-9]+)\s*$', check.stdout) == [str(summary['pages']).encode()],
            'Senate summary PDF page count differs from its reported range')


def _day(coverage, row, routes, entries, gaps, receipts, bodies):
    journal, day = row['journal'], row['nominal_date']
    stamp = date.fromisoformat(day)
    listing = row['calendar_url']
    controller, publication, filters = routes
    require(listing in coverage['listing_urls'] and receipts.get(listing) == (controller, row['calendar_sha256'])
            and listing.partition('?')[0] == CALENDAR and parse_qs(urlsplit(listing).query, keep_blank_values=True)
            == {'mes': [str(stamp.month)], 'ano': [str(stamp.year)], 'veiculo': [filters[journal]], 'tipo': [publication]},
            'Senate calendar is not bound to its journal and nominal month')
    code, has_supplement = _calendar_primary(bodies.read(row['calendar_sha256']), stamp)
    ids = row['edition_ids']
    require((code is None and ids == []) or (code is not None and ids and ids[0] == code),
            'Senate day edition inventory differs from the retained calendar')
    for index, identifier in enumerate(ids):
        key = journal, day, identifier
        require(key in entries, 'Senate calendar references an absent or already verified edition')
        edition = entries.pop(key)
        parent = ENTRY + '/' + str(code) if index else listing
        require(edition['primary_id'] == (code if index else None), 'Senate supplement principal differs from its calendar')
        supplements = _edition_metadata(edition, key, parent, receipts, bodies)
        if not index:
            require(supplements == ids[1:] and bool(supplements) == has_supplement,
                    'Senate day supplement inventory differs from the retained viewer')
        _verify_summary(edition, key, gaps, receipts, bodies)


def _reconcile_claims(coverage, result):
    start, end = map(date.fromisoformat, result['window'])
    expected = {(journal, (start + timedelta(days=offset)).isoformat()) for journal in JOURNALS
                for offset in range((end - start).days + 1)}
    gaps = [gap for gap in result['gaps'] if gap.get('kind') == KIND]
    require(all(gap['scope'] == coverage['scope']
                and gap['stage'] in ('calendar', 'edition_inventory', 'summary', 'edition_body') for gap in gaps),
            'Senate journal gap has no supported scope or stage')
    unavailable = [(gap['journal'], gap['nominal_date']) for gap in gaps if gap['stage'] in ('calendar', 'edition_inventory')]
    days = [(row['journal'], row['nominal_date']) for row in coverage['days']]
    require(len(set(days + unavailable)) == len(days + unavailable) and set(days + unavailable) == expected,
            'Senate journal observation does not account for every nominal date')
    entries = {(row['journal'], row['nominal_date'], row['id']): row for row in coverage['editions']}
    unscanned = [((gap['journal'], gap['nominal_date'], gap['edition_id']), gap['url'])
                 for gap in gaps if gap['stage'] == 'edition_body']
    summaries = [(gap['journal'], gap['nominal_date'], gap['edition_id']) for gap in gaps if gap['stage'] == 'summary']
    require(len(entries) == len(coverage['editions']) == len(unscanned)
            and dict(unscanned) == {key: row['url'] for key, row in entries.items()}
            and all(gap['reason'] == 'senado_journal_edition_content_unscanned' for gap in gaps if gap['stage'] == 'edition_body'),
            'Senate index requires exactly one unscanned body gap per edition')
    require(len(set(summaries)) == len(summaries) and set(summaries) <= entries.keys(),
            'Senate index has duplicate or unbound summary gaps')
    require(sorted({row['calendar_url'] for row in coverage['days']}) == coverage['listing_urls'],
            'Senate journal calendar list differs from its nominal dates')
    return entries, set(summaries)


def verify_senado_journal_index(coverage, result, receipts, bodies):
    """Verify rooted issue and summary receipts while requiring a body gap for every issue."""
    markup = _root_chain(result, coverage, receipts, bodies)
    controller = _script(markup, 'calendario-controller', b'/diarios/resources/calendario-html?mes=', receipts, bodies)
    _script(markup, 'pdf-viewer-facade', b'/diarios/BuscaPaginasDiario?codDiario=', receipts, bodies)
    routes = controller, _filter(markup, 'data_publicacao'), {
        journal: _filter(markup, 'veiculo_' + suffix) for journal, suffix in JOURNALS.items()}
    entries, summaries = _reconcile_claims(coverage, result)
    for row in coverage['days']:
        _day(coverage, row, routes, entries, summaries, receipts, bodies)
    require(not entries, 'Senate edition has no exact calendar binding')
