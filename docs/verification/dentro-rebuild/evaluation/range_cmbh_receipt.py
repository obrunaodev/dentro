"""Verify Câmara municipal date and caption claims from retained publisher bytes."""
from datetime import date, timedelta
from html.parser import HTMLParser
import json
import re
import unicodedata
from urllib.parse import urljoin


HOUSE = 'https://www.cmbh.mg.gov.br/'
CONTESTS = HOUSE + 'transparencia/concursos'
PUBLISHER = 'https://dom-web.pbh.gov.br/'
API_ORIGIN = 'https://api-dom.pbh.gov.br'
API = API_ORIGIN + '/api/v1'
NAME = 'Câmara Municipal de Belo Horizonte'
MONTHS = 'janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro'.split()
BLOCKS = {'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}


def _require(value, message):
    if not value:
        raise ValueError(message)


class _Text(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.links, self.scripts, self.blocks, self.pending = [], [], [], []
        self.zones = {'field-name-body': [], 'menu-name-menu-concursos': []}
        self.divs = [set()]
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, pairs):
        entries = dict(pairs)
        if tag == 'div':
            self.divs.append(self.divs[-1] | (self.zones.keys() & set(entries.get('class', '').split())))
        if tag == 'script' and entries.get('src') and sum(key == 'src' for key, _ in pairs) == 1:
            self.scripts.append(entries['src'])
        if tag in BLOCKS or (tag == 'a' and entries.get('href') and sum(key == 'href' for key, _ in pairs) == 1):
            parts = []
            self.pending.append((tag, parts))
            if tag == 'a':
                link = (entries['href'], parts)
                self.links.append(link)
                for zone in self.divs[-1]:
                    self.zones[zone].append(link)
            else:
                self.blocks.append(parts)

    def handle_endtag(self, tag):
        if tag == 'div' and len(self.divs) > 1:
            self.divs.pop()
        for index in reversed(range(len(self.pending))):
            if self.pending[index][0] == tag:
                self.pending.pop(index)
                return

    def handle_data(self, text):
        for _, parts in self.pending:
            parts.append(text)


def _read(url, receipts, bodies):
    return bodies.read(receipts[url][1])


def _object(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), 'Duplicate fields in CMBH evidence')
    return result


def _fold(text):
    decomposed = unicodedata.normalize('NFD', text.casefold())
    return ' '.join(''.join(char for char in decomposed if not unicodedata.combining(char)).split())


def _portaria(value):
    value = _fold(value).removesuffix('.')
    match = re.fullmatch(r'portaria n[º°o.]?\s*([0-9][0-9.]{0,11})(?:\s*/\s*([0-9]{4})'
                         r'|, de ([0-9]{1,2}) de ([a-z]+) de ([0-9]{4}))', value)
    if not match:
        return None, None
    number, year, day, month, written_year = match.groups()
    if '.' in number and not re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{3})+', number):
        return None, None
    signed = date(int(written_year), MONTHS.index(month) + 1, int(day)).isoformat() if written_year else None
    return number.replace('.', '') + '/' + (year or written_year), signed


def _sections(html):
    sections, current = {}, None
    for parts in _Text(html).blocks:
        paragraph = ''.join(parts)
        number, signed = _portaria(paragraph)
        if number:
            if number in sections and sections[number][0] != signed:
                raise ValueError('CMBH act heading dates conflict')
            current = sections.setdefault(number, (signed, set()))
        elif current is not None:
            text = _fold(paragraph)
            if re.search(r'\bnomear\b', text):
                current[1].update(re.findall(r'\bapos aprovacao no concurso publico (?:n[º°o.]?\s*)?([\d]{1,4}/[\d]{4})\b', text))
    return [{'number': number, 'signed_date': signed, 'concurso_appointments': sorted(appointments)}
            for number, (signed, appointments) in sections.items()]


def _linked_reader(result, receipts, bodies):
    _require(result['root_url'] == HOUSE and receipts.get(PUBLISHER, (None,))[0] == HOUSE,
             'CMBH gazette was not reached through the institutional portal')
    house = _Text(_read(HOUSE, receipts, bodies).decode('utf-8'))
    _require(PUBLISHER in {urljoin(HOUSE, href).rstrip('/') + '/' for href, _ in house.links},
             'CMBH homepage does not link the municipal gazette')
    shell = _Text(_read(PUBLISHER, receipts, bodies).decode('utf-8'))
    env = PUBLISHER + 'env.json'
    _require(env in receipts, 'CMBH gazette API has no retained environment declaration')
    bundle = receipts[env][0]
    _require(bundle in receipts and receipts[bundle][0] == PUBLISHER
             and bundle in {urljoin(PUBLISHER, src) for src in shell.scripts}, 'CMBH reader bundle is not rooted')
    app = _read(bundle, receipts, bodies)
    markers = (b'/v1/edicoes/buscarpublicacaopordata', b'/sumario', b'/v1/edicoes/atos/', b',"/publicado")')
    _require(all(marker in app for marker in markers)
             and json.loads(_read(env, receipts, bodies), object_pairs_hook=_object).get('VUE_APP_URL_API') == API_ORIGIN,
             'CMBH gazette bundle does not advertise the claimed API')
    return bundle


def _valid_act(item, edition, stamp, summary, native, receipts, bodies):
    body_url = f'{API}/edicoes/atos/{native}/publicado'
    if receipts.get(body_url, (None,))[0] != summary:
        raise ValueError('CMBH act body does not come from its edition summary')
    envelope = json.loads(_read(body_url, receipts, bodies), object_pairs_hook=_object)
    _require(envelope['success'] is True, 'CMBH act publication envelope is incomplete')
    body = envelope['data']
    org = body['orgao']
    title, issuer = item['descricao'], item['orgao']['id']
    identifiers = {'id': int(native), 'edicao_id': edition, 'orgao_id': issuer}
    _require(all(type(body.get(key)) is int and body[key] == value for key, value in identifiers.items())
             and body['titulo_ato'] == title and type(org['id']) is int and org['id'] == issuer
             and (org['nome_orgao'], org['sigla_orgao'], org['poder']) == (NAME, 'CMBH', 'L'),
             'CMBH act body does not corroborate issuer, edition, title and identity')
    html = body['conteudo_html']
    _require(isinstance(html, str) and html.lstrip().startswith('<') and re.search(r'>\s*[^<\s]', html),
             'CMBH act body has no visible HTML text')
    url = f'{PUBLISHER}visualizacao/ato/{native}'
    return {'kind': 'act', 'url': url, 'date': stamp, 'title': title, 'issuer': NAME, 'issuer_id': issuer,
            'publication_id': native, 'edition_id': edition, 'listing_url': summary, 'body_url': body_url,
            'body_sha256': receipts[body_url][1], 'portarias': _sections(html),
            'locator': {'publication_id': native, 'edition_id': edition, 'summary_url': summary}}


def _archive_day(report, bundle, receipts, bodies, dom_inventory, gaps):
    stamp = report['date']
    listing = f'{API}/edicoes/buscarpublicacaopordata?data={stamp}'
    _require(report['listing_url'] == listing, 'CMBH listing refers to a different date')
    expected = []
    editions = {}
    try:
        _require(receipts.get(listing, (None,))[0] == bundle, 'CMBH date listing was not reached via the bundle')
        envelope = json.loads(_read(listing, receipts, bodies), object_pairs_hook=_object)
        _require(set(envelope) <= {'success', 'data', 'message'}, 'CMBH date listing declares unverified metadata')
        editions, summaries, complete = dom_inventory(stamp, receipts, bodies)
    except (AttributeError, KeyError, TypeError, ValueError):
        _require(report['state'] == 'blocked' and listing in gaps and report['edition_ids'] == []
                 and report['publication_count'] == 0, 'CMBH dates are missing from the retained listing')
        return expected
    for edition, summary in editions.items():
        try:
            rows = summaries[summary]
            candidates = [(native, item) for native, item in rows.items() if _belongs_to_house(item)]
        except (AttributeError, KeyError, TypeError, ValueError):
            _require(summary in gaps, 'CMBH edition has no complete summary or reported gap')
            complete = False
            continue
        for native, item in candidates:
            try:
                expected.append(_valid_act(item, edition, stamp, summary, native, receipts, bodies))
            except (AttributeError, KeyError, TypeError, ValueError):
                _require(f'{API}/edicoes/atos/{native}/publicado' in gaps, 'CMBH edition omitted an act body gap')
                complete = False
    _require(report['edition_ids'] == list(editions) and report['publication_count'] == len(expected)
             and report['state'] == ('complete' if complete else 'partial'),
             'CMBH date summary differs from its retained editions or bodies')
    return expected


def _belongs_to_house(item):
    org = item['orgao']
    name, sigla = org['nome_orgao'] == NAME, org.get('sigla_orgao') == 'CMBH'
    _require(name == sigla and (not name or type(org['id']) is int and org['id'] > 0),
             'CMBH summary contains conflicting issuer fields')
    return name


def _verify_appointment_route(listing, receipts, bodies):
    branch = listing.rsplit('/', 1)[0]
    for url, parent in ((CONTESTS, HOUSE), (branch, CONTESTS), (listing, branch)):
        _require(receipts.get(url, (None,))[0] == parent, 'CMBH appointment archive navigation is unrooted')
        page = _Text(_read(parent, receipts, bodies).decode('utf-8'))
        links = page.zones['menu-name-menu-concursos'] if parent == CONTESTS else page.links
        targets = {urljoin(parent, href) for href, _ in links}
        _require(url in targets, 'CMBH appointment archive navigation is absent from the retained page')
        if parent == CONTESTS:
            years = [target for target in targets if re.fullmatch(re.escape(CONTESTS) + r'/[0-9]{4}', target)]
            _require(years and url == max(years), 'CMBH appointment index differs from the most recent concurso link')


def _caption_sources(coverage, window, receipts, bodies):
    captions = set()
    for page in coverage['pages']:
        listing = page['url']
        _require(re.fullmatch(r'https://www\.cmbh\.mg\.gov\.br/transparencia/concursos/[0-9]{4}/nomeacoes', listing)
                 and receipts.get(listing, (None, None))[1] == page['sha256'],
                 'CMBH appointment captions do not come from the official archive')
        _verify_appointment_route(listing, receipts, bodies)
        archive = _Text(_read(listing, receipts, bodies).decode('utf-8'))
        for href, parts in archive.zones['field-name-body']:
            url = urljoin(listing, href)
            caption = ' '.join(''.join(parts).split())
            match = re.search(r' - ([0-9]{2})/([0-9]{2})/([0-9]{4})$', caption)
            if match and url.startswith(PUBLISHER + 'visualizacao/ato/'):
                day, month, year = map(int, match.groups())
                try:
                    stamp = date(year, month, day).isoformat()
                except ValueError:
                    continue
                if window[0] <= stamp <= window[1]:
                    captions.add((listing, url, caption, stamp))
    return captions


def _verify_captions(coverage, result, acts, receipts, bodies):
    sources = _caption_sources(coverage, result['window'], receipts, bodies)
    citations = coverage['caption_resolutions']
    keys = [(row['listing_url'], row['linked_url'], row['caption'], row['caption_date']) for row in citations]
    _require(len(keys) == len(sources) and set(keys) == sources, 'CMBH caption inventory differs from retained links')
    references = {item['url']: {key: item[key] for key in ('url', 'date', 'title', 'portarias')} for item in acts}
    for row in citations:
        try:
            number, _ = _portaria(row['caption'].rpartition(' - ')[0])
        except ValueError:
            number = None
        named = [item for item in references.values() if any(section['number'] == number for section in item['portarias'])]
        linked = references.get(row['linked_url'])
        status = 'ambiguous' if len(named) > 1 else 'unresolved'
        if len(named) == 1 and linked:
            status = 'confirmed' if linked == named[0] else 'conflict'
        _require((number, linked, status) == (row['claimed_portaria'], row['linked_publication'], row['status'])
                 and len(named) == len(row['named_publications']) and all(item in named for item in row['named_publications'])
                 and len({item['url'] for item in row['named_publications']}) == len(named),
                 'CMBH caption resolution differs from the numbered official acts')
        if status in ('unresolved', 'ambiguous'):
            _require(any(gap['reason'] == f'cmbh_caption_{status}' and gap['url'] == row['listing_url']
                         for gap in result['gaps']), 'CMBH caption conflict has no reported gap')


def verify_cmbh_archive(result, receipts, bodies, dom_inventory):
    """Reconstruct municipal legislative publications and caption discrepancies from exact bodies."""
    archives = [row for row in result['archive_coverage'] if row.get('kind') == 'cmbh_dom_archive']
    _require(len(archives) == 1 and result['root']['id'] == 'bh-legislative', 'Unexpected CMBH archive claim')
    archive = archives[0]
    _require(archive['url'] == PUBLISHER and archive['issuer'] == NAME, 'CMBH archive exceeds its institutional scope')
    gaps = {row['url'] for row in result['gaps'] if row.get('stage') in ('reader_protocol', 'edition_summary',
                                                                        'edition_listing', 'act_body')}
    acts = []
    if archive['days']:
        bundle = _linked_reader(result, receipts, bodies)
        start, end = map(date.fromisoformat, result['window'])
        dates = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
        _require([row['date'] for row in archive['days']] == dates, 'CMBH archive does not account for its full window')
        for row in archive['days']:
            acts.extend(_archive_day(row, bundle, receipts, bodies, dom_inventory, gaps))
    else:
        _require(PUBLISHER in gaps, 'CMBH archive omitted its reader protocol gap')
    accepted = [row['listing_url'] for row in archive['days'] if row['state'] != 'blocked']
    expected_state = 'blocked' if not accepted else 'partial' if gaps else 'complete'
    _require(archive['listing_urls'] == accepted and archive['state'] == expected_state,
             'CMBH archive state differs from its official daily evidence')
    observed = {item['url']: item for item in result['publications']}
    _require(len(observed) == len(acts) == len(result['publications'])
             and all(observed.get(item['url']) == item for item in acts),
             'CMBH publications differ from the issuer-scoped DOM bodies')
    captions = [row for row in result['archive_coverage'] if row['id'] == 'municipal-legislative-appointments']
    _require(len(captions) == 1 or any(gap.get('stage') == 'appointment_index' for gap in result['gaps']),
             'CMBH archive omitted the appointment index observation')
    for row in captions:
        _verify_captions(row, result, acts, receipts, bodies)
