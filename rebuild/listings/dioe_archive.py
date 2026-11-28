"""Read the date filter advertised by a municipality's delegated DiOE archive."""

from datetime import date, timedelta
import json
import re
from time import monotonic
from urllib.parse import urlsplit

from rebuild.core.text import dates, normalized
from rebuild.core.encoding import digest
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.transport.http import MAX_RESPONSE, MIB
from rebuild.transport.bodies import retain


TENANT = re.compile(r'https://(?:www\.)?imprensaoficialmunicipal\.com\.br/([a-z0-9]+(?:[_-][a-z0-9]+)*)/?')
API = 'https://dosp.com.br/api/index.php/'
_FILTER = re.compile(rb"var urlapi\s*=\s*'dioedata'\s*\$?\s*\.ajax\(\{\s*url:\s*'"
                     + re.escape(API.encode()) + rb"'\+urlapi\+'\.js/([1-9][0-9]{0,8})/'\+datai\+'/'\+dataf\+'\?callback=dioe'")


def journal(listing, scope, city, portal):
    """Bind the official portal, tenant heading and publisher-advertised date controls."""
    host = urlsplit(portal).hostname
    if (not scope.startswith('municipal:executive:35:') or not host or not host.endswith(('.sp.gov.br','.sp.leg.br'))
            or not TENANT.fullmatch(listing.url) or listing.status != 200):
        raise ValueError('dioe_municipal_delegation_unverified')
    nodes = read_archive_html(listing).nodes
    heading = 'diario oficial - ' + city
    titles = {normalized(' '.join(n['text'])) for n in nodes if n['tag'] == 'h1'}
    controls = {n['attrs'].get('id') for n in nodes if n['tag'] == 'input'}
    clients = {n['attrs'].get('data-cid') for n in nodes if n['tag'] == 'form' and n['attrs'].get('id') == 'busca-ia'}
    scripts = {m.decode() for m in _FILTER.findall(listing.raw)}
    if heading not in titles or not {'from', 'to', 'filtrodata'} <= controls or len(scripts) != 1 or scripts != clients:
        raise ValueError('dioe_tenant_heading_or_date_filter_changed')
    witness = {'title': heading, 'archive': listing.url, 'issuer_portal': portal, 'scope': scope, 'dioe_client': scripts.pop()}
    if host.endswith('.sp.leg.br'):
        from rebuild.listings.national_source_leads import municipal_peer
        witness['sibling_scope'] = municipal_peer(scope)
    return witness


def index_url(journal, day):
    """Build only the exact date query witnessed by the enrolled publisher."""
    client = journal['dioe_client']
    if not isinstance(client, str) or not re.fullmatch(r'[1-9][0-9]{0,8}', client) or type(day) is not date:
        raise ValueError('dioe_invalid_client_or_date')
    return f'{API}dioedata.js/{client}/{day}/{day}?callback=dioe'


def members(response, witness, day):
    """Require the exact callback, date, tenant, issue identifier and original URL for each edition."""
    wrap = re.fullmatch(rb'\s*dioe\((\{.*\})\);\s*', response.raw, re.S) if len(response.raw) <= MIB else None
    if response.url != index_url(witness, day) or response.status != 200 or not wrap:
        raise ValueError('dioe_dated_index_unverified')
    payload = json.loads(wrap[1])
    rows = payload.get('data') if isinstance(payload, dict) else None
    if isinstance(rows, dict) and rows.get('error') == {'code': 400, 'message': 'Bad Request: Nenhum resultado encontrado.'}:
        return {}
    if not isinstance(rows, list) or not 1 <= len(rows) <= 80:
        raise ValueError('dioe_edition_list_incomplete')
    tenant = TENANT.fullmatch(witness['archive'])[1].replace('_', '-')
    result, ids = {}, set()
    for row in rows:
        if not isinstance(row, dict) or row.get('data') != day.isoformat():
            raise ValueError('dioe_edition_date_mismatch')
        number, identifier, total, url = (row.get(k) for k in ('edicao_do', 'iddo', 'pgtotal', 'link'))
        if (not isinstance(number, str) or not re.fullmatch(r'[1-9][0-9]{0,7}[A-Za-z]?', number)
                or type(identifier) is not int or not 0 < identifier <= 10**10 or type(total) is not int or not 1 <= total <= 4096):
            raise ValueError('dioe_edition_identity_invalid')
        prefix = f'https://dosp.com.br/diario/sp/{tenant}/{day}/ed-{number.lower()}-{identifier}-'
        if (not isinstance(url, str) or not re.fullmatch(re.escape(prefix) + r'[a-f0-9]{12}\.pdf', url)
                or identifier in ids or url in result):
            raise ValueError('dioe_original_url_or_identity_mismatch')
        result[url] = (number, total)
        ids.add(identifier)
    return result


def verify_pdf(pages, witness, day, member):
    """Verify the printed journal, city, date, edition number and actual page count."""
    number, total = member
    if len(pages) != total:
        raise ValueError('dioe_original_page_count_mismatch')
    city = re.escape(witness['title'].removeprefix('diario oficial - '))
    # Some covers overprint their city banner. The second page repeats a complete running masthead.
    headings = [normalized(line) for p in pages[:2] for line in p.splitlines()[:12] if line.strip()]
    number_rx = r'\bedicao\s*(?:n[º°o.]\s*)?' + re.escape(number.lower()) + r'(?!\w)'
    def dated(line):
        return re.search(number_rx, line) and dates(re.sub(r'(\d{4})(?=ano\b)', r'\1 ', line)) == {day.isoformat()}
    if not any(dated(line) for line in headings):
        raise ValueError('dioe_original_date_or_number_mismatch')
    municipal_banner = r'(?:imprensa oficial|diario oficial)\s*[-–]\s*municipio de ' + city + r'\s+(?:(?:segunda|terca|quarta|quinta|sexta)-feira|sabado|domingo)\b'
    cover_head = [normalized(line) for line in pages[0].splitlines()[:8] if line.strip()]
    named = any(pair == ('diario oficial','municipio de ' + witness['title'].removeprefix('diario oficial - '))
                for pair in zip(cover_head, cover_head[1:]))
    if not (named or any(re.match(municipal_banner, line) and dated(line) for line in headings)
            or re.search(r'\bpublicacao oficial do municipio de ' + city + r'\s*,\s*conforme lei municipal\b',
                         normalized(pages[0][-2000:]).replace('ﬁ', 'fi'))):
        raise ValueError('dioe_original_city_mismatch')


def read_day(listing, witness, day, fetch, deadline, *, screen):
    """Retain every advertised original and expose each missing or unverified edition as a gap."""
    from rebuild.listings.range_directory_edition import _screen
    root = listing.url
    result = {'editions': [], 'publications': [], 'gaps': []}
    url = index_url(witness, day)
    try:
        index = fetch(url, parent=root)
        entries = members(index, witness, day)
    except (OSError, ValueError) as error:
        result['gaps'].append({'url': url, 'date': day.isoformat(), 'reason': str(error)[:200]})
        return result
    listing_sha = retain(fetch.directory, listing.raw)
    index_sha = retain(fetch.directory, index.raw)
    if not entries:
        result['gaps'].append({'url': index.url, 'date': day.isoformat(), 'reason': 'date_absence_unproven'})
    for url, member in entries.items():
        try:
            pdf = fetch(url, parent=index.url, limit=MAX_RESPONSE, timeout=25)
            if pdf.url != url or pdf.status != 200:
                raise ValueError('dioe_original_redirected_or_unavailable')
            pages = _pdf_text(pdf.raw, deadline)
            verify_pdf(pages, witness, day, member)
        except (ValueError, OSError) as error:
            result['gaps'].append({'url': url, 'date': day.isoformat(), 'reason': str(error)[:200]})
            continue
        checksum = retain(fetch.directory, pdf.raw)
        text_sha = retain(fetch.directory, '\f'.join(pages).encode())
        result['editions'].append({'edition_url': url, 'date': day.isoformat(), 'edition_sha256': checksum,
                                   'number': member[0], 'pages': len(pages), 'reader': 'dated_pdf_archive',
                                   'listing_sha256': listing_sha, 'page_text_sha256': text_sha,
                                   'index_url': index.url, 'index_sha256': index_sha})
        if screen:
            _screen(result, pages, url, day.isoformat(), fetch.directory, checksum, text_sha, deadline)
    return result


def qualify(listing, witness, issuer, end, bodies, deadline, fetch):
    """Require a complete dated set of original PDFs before enrolling the delegated journal."""
    from rebuild.listings.range_municipal_referral import PROTOCOL
    from rebuild.listings.source_discovery_worker import _fetch
    from rebuild.listings.range_http import _one_request
    def read(url, **options):
        if fetch is _fetch and options.get('limit') == MAX_RESPONSE:
            return _one_request(url, 'GET', None, {}, MAX_RESPONSE, deadline, contexts={})
        return fetch(url, deadline)
    read.directory = bodies
    issue = 'dioe_recent_edition_unverified'
    for offset in range(7):
        if monotonic() >= deadline:
            break
        day = end - timedelta(days=offset)
        result = read_day(listing, witness, day, read, deadline, screen=False)
        if result['gaps']:
            issue = result['gaps'][0]['reason']
            continue
        sample = result['editions'][0]
        if 'sibling_scope' in witness:
            from rebuild.listings.dioe_sibling import colophon
            sample = next((e for e in result['editions'] if colophon(
                (bodies / e['page_text_sha256']).read_bytes().split(b'\f',1)[0].decode(), witness,issuer)), None)
            if sample is None:
                issue = 'dioe_sibling_executive_colophon_unverified'
                continue
        originals = {e['edition_url']: e['edition_sha256'] for e in result['editions']}
        sha = digest(listing.raw)
        ready = {'state': 'ready', 'protocol': PROTOCOL, 'scope': witness['scope'], 'edition_day': day.isoformat(),
                 'issuer': issuer, 'listing_sha256': sha, 'originals': originals, 'edition_journal': witness}
        return {'listing_sha256': sha, 'edition_day': day.isoformat(), 'daily_reader': ready,
                'index_url': sample['index_url'], 'index_sha256': sample['index_sha256'],
                'original_url': sample['edition_url'], 'original_sha256': sample['edition_sha256']}
    raise ValueError(issue)
