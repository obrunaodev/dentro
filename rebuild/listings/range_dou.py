"""Enumerate exact-date Diário Oficial da União reader sections."""
from collections import Counter
from dataclasses import dataclass
from datetime import date
from html import unescape
from html.parser import HTMLParser
import re
from urllib.parse import parse_qs, urlencode, urldefrag, urljoin, urlsplit

from rebuild.blind.protocol import section_matches
from rebuild.institutions.source import decode

PRIMARY = ('DO1', 'DO2', 'DO3')
SECTION_BYTES = 8 * 1024 * 1024
SLOW_SECTION_SECONDS = 45
SECTION_TIMEOUTS = frozenset({'transport_TimeoutError', 'response_deadline'})
TAGS_BYTES = 64 * 1024
HTML_ACCEPT = 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'
EXTRA_CODE = re.compile(r'DO[123][A-Z0-9_]{1,24}')
MAX_EXTRA_CODES = 12
SLUG = re.compile(r'[a-zA-Z0-9_.*/~!\-]+-(\d+)')
PUBLISHER = 'https://www.in.gov.br'
ALTERNATE_READER = PUBLISHER + '/web/guest/leiturajornal'
PUBLISHER_HOME = 'https://www.gov.br/imprensanacional/pt-br'
DOU_IFRAME = PUBLISHER + '/web/guest/iframe-gov.br'
MAX_DISCOVERY_REQUESTS = 8
HTML_BLOCK = re.compile(r'"@type"\s*:\s*"html"\s*,\s*"html"\s*:\s*("(?:[^"\\]|\\.)*")')


class _Page(HTMLParser):
    def __init__(self, raw):
        super().__init__()
        self.links = []
        self.extra_codes = set()
        self.scripts = []
        self.params = []
        self.dou_iframe = False
        self._script = None
        self.feed(raw.decode('utf-8'))
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == 'iframe' and [value for name, value in attrs if name == 'src'] == [DOU_IFRAME]:
            self.dou_iframe = True
        attrs = dict(attrs)
        href = attrs.get('href')
        if tag == 'a' and href:
            self.links.append(href)
        section = attrs.get('data-section')
        if section and attrs.get('id') == 'badge-' + section:
            self.extra_codes.add(section.upper())
        if tag == 'script' and not attrs.get('src'):
            medium = attrs.get('type', '')
            if medium == 'application/json' and attrs.get('id') == 'params':
                self._script = self.params
            elif medium in ('', 'text/javascript', 'application/javascript'):
                self._script = self.scripts

    def handle_endtag(self, tag):
        if tag == 'script':
            self._script = None

    def handle_data(self, data):
        if self._script is not None:
            self._script.append(data)


@dataclass(frozen=True)
class _Reader:
    url: str
    listing: str
    tags: str
    articles: str
    extra_codes: frozenset
    alternate: str | None


def _site(url):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.netloc not in ('www.gov.br', 'www.in.gov.br')
            or parsed.fragment):
        raise ValueError('URL is outside the official DOU navigation')
    return parsed


def _get(fetch, url, parent, limit, *, wants_json=False, timeout=None):
    accept, expected = ('application/json', 'application/json') if wants_json else (HTML_ACCEPT, 'text/html')
    options = {} if timeout is None else {'timeout': timeout}
    response = fetch(url, parent=parent, limit=limit, headers={'Accept': accept}, **options)
    _site(response.url)
    if response.status != 200:
        raise ValueError(f'HTTP {response.status}')
    medium = response.headers.get('content-type', '').partition(';')[0].strip().lower()
    if medium != expected or not 0 < len(response.raw) <= limit:
        raise ValueError('Missing or unexpected response body')
    return response


def _navigation(url):
    parsed = _site(url)
    if parsed.query:
        return 0
    if parsed.netloc == 'www.in.gov.br':
        return {'/leiturajornal': 4, '/web/guest/leiturajornal': 3,
                '/servicos/diario-oficial-da-uniao': 2, '/': 1}.get(parsed.path, 0)
    return 2 if parsed.path.rstrip('/') == '/imprensanacional/pt-br/servicos/diario-oficial-da-uniao' else 0


def _reader(page, url, links):
    if _site(url).netloc != 'www.in.gov.br':
        return None
    scripts = '\n'.join(page.scripts)
    listing = re.search(r'["\'](/[A-Za-z0-9_/-]+)\?data=["\']\s*\+\s*date\s*\+\s*["\']&secao=', scripts)
    tags = re.search(r'["\'](/[A-Za-z0-9_/-]+/getTags)\?date=["\']\s*\+\s*date\b', scripts)
    articles = re.search(r'["\'](/[A-Za-z0-9_/-]+/)["\']\s*\+\s*urlTitle\b', scripts)
    if not (listing and tags and articles and page.params and page.extra_codes):
        return None
    paths = [match[1] for match in (listing, tags, articles)]
    if any(path.startswith('//') or '//' in path for path in paths):
        raise ValueError('Invalid official DOU reader paths')
    if any(not EXTRA_CODE.fullmatch(code) for code in page.extra_codes):
        raise ValueError('Malformed extra-edition controls in official DOU reader')
    listing_url, tags_url, articles_url = (PUBLISHER + path for path in paths)
    alternate = ALTERNATE_READER if ALTERNATE_READER in links and ALTERNATE_READER != listing_url else None
    return _Reader(url, listing_url, tags_url, articles_url, frozenset(page.extra_codes), alternate)


def _publisher_iframe(page):
    if page.dou_iframe:
        return True
    for script in page.scripts:
        if not script.lstrip().startswith('window.__data='):
            continue
        # The Volto bootstrap includes JavaScript values. Decode only the inert HTML-block string.
        for match in HTML_BLOCK.finditer(script):
            try:
                html = decode(match[1].encode('utf-8')).encode('utf-8')
            except ValueError:
                continue
            if _Page(html).dou_iframe:
                return True
    return False


def _discover(root, fetch):
    _site(root)
    pending, visited, last_error = [(root, None)], set(), None
    for _ in range(MAX_DISCOVERY_REQUESTS):
        if not pending:
            break
        url, parent = pending.pop()
        if url in visited:
            continue
        visited.add(url)
        try:
            response = _get(fetch, url, parent, SECTION_BYTES)
            page = _Page(response.raw)
        except ValueError as error:
            last_error = error
            continue
        links = set()
        for href in page.links:
            try:
                target = urldefrag(urljoin(response.url, href)).url
                if _navigation(target):
                    links.add(target)
            except ValueError:
                continue
        try:
            reader = _reader(page, response.url, links)
        except ValueError as error:
            last_error = error
            continue
        if reader:
            return reader
        visited.add(response.url)
        if response.url in (PUBLISHER_HOME, PUBLISHER_HOME + '/') and _publisher_iframe(page):
            links.add(DOU_IFRAME)
        choices = sorted(links - visited, key=lambda link: (-_navigation(link), link))
        pending.extend((target, response.url) for target in reversed(choices))
    if last_error is not None:
        raise last_error
    raise ValueError('Official DOU reader and date routes were not discovered')


def _flags(value, required):
    if (not isinstance(value, dict) or not required <= value.keys()
            or len(value) > MAX_EXTRA_CODES
            or any(not EXTRA_CODE.fullmatch(code) or type(flag) is not bool for code, flag in value.items())):
        raise ValueError('Malformed or incomplete DOU edition flags')
    return value


def _advertised(reader, url, fetch):
    response = _get(fetch, url, reader.url, TAGS_BYTES, wants_json=True)
    if response.url != url:
        raise ValueError('DOU edition flags redirected away from the requested date')
    envelope = decode(response.raw)
    data = envelope.get('serializable') if isinstance(envelope, dict) else None
    flags = data.get('jsonObject') if isinstance(data, dict) else None
    return _flags(flags, reader.extra_codes)


def _publication(row, sections, reader, day, listing_url):
    if not isinstance(row, dict) or row.get('pubDate') != day.strftime('%d/%m/%Y'):
        raise ValueError('DOU publication date differs from its listing date')
    slug, title, section, edition = (row.get(k) for k in ('urlTitle', 'title', 'pubName', 'editionNumber'))
    identity = SLUG.fullmatch(slug) if isinstance(slug, str) else None
    # The publisher's article slug is opaque and can contain consecutive internal slashes.
    if (not identity or slug.startswith('/') or any(part in ('.', '..') for part in slug.split('/'))
            or not isinstance(title, str) or not unescape(title).strip()
            or not isinstance(section, str) or section not in sections
            or not isinstance(edition, str) or not edition.strip()):
        raise ValueError('Malformed DOU publication identity')
    item = {'url': reader.articles + slug, 'title': unescape(title).strip(), 'date': day.isoformat(),
            'publication_id': identity[1], 'section': section, 'listing_url': listing_url,
            'locator': {'edition_number': edition}}
    if isinstance(row.get('numberPage'), str) and row['numberPage']:
        item['locator']['page'] = row['numberPage']
    for original, output in (('hierarchyStr', 'issuer'), ('content', 'excerpt'), ('artType', 'publication_type')):
        if isinstance(row.get(original), str):
            item[output] = row[original]
    return item


def _read_section(reader, day, section, url, parent, fetch, *, timeout=None):
    response = _get(fetch, url, parent, SECTION_BYTES, timeout=timeout)
    actual, expected = urlsplit(response.url), urlsplit(url)
    params = parse_qs(actual.query, keep_blank_values=True)
    formatted = day.strftime('%d-%m-%Y')
    if (actual.netloc != expected.netloc or actual.path != expected.path
            or params.keys() != {'data', 'secao'} or params['data'] != [formatted] or len(params['secao']) != 1
            or params['secao'][0].upper() != section):
        raise ValueError('DOU listing redirected away from the requested date or section')
    payload = _Page(response.raw).params
    data = decode(payload[0].encode('utf-8')) if len(payload) == 1 else None
    returned = data.get('section') if isinstance(data, dict) else None
    if (not isinstance(returned, str) or not section_matches(section, returned)
            or data.get('dateUrl') != formatted or not isinstance(data.get('jsonArray'), list)):
        raise ValueError('Malformed DOU listing or mismatched date and section')
    flags = _flags(data.get('typeNormDay'), reader.extra_codes)
    codes = returned.upper().split(',')
    sections = set(codes)
    if len(sections) != len(codes) or any(not EXTRA_CODE.fullmatch(code) for code in codes[1:]):
        raise ValueError('Malformed grouped extra edition')
    publications = [_publication(row, sections, reader, day, response.url) for row in data['jsonArray']]
    ids = {item['publication_id'] for item in publications}
    if len(ids) != len(publications) or (section not in PRIMARY and not publications):
        raise ValueError('DOU section has duplicate identities or advertises an empty extra edition')
    return response.url, flags, publications


def _section(reader, day, section, parent, fetch):
    attempts = [(reader.listing, code, parent, None) for code in (section.lower(), section)]
    if reader.alternate:
        attempts.append((reader.alternate, section.lower(), reader.url, None))
    errors, extended = [], False
    for index, (listing, code, request_parent, timeout) in enumerate(attempts):
        url = listing + '?' + urlencode({'data': day.strftime('%d-%m-%Y'), 'secao': code})
        try:
            return _read_section(reader, day, section, url, request_parent, fetch, timeout=timeout), None
        except ValueError as error:
            reason = str(error)
            errors.append({'url': url, 'reason': reason})
            if not extended and section == 'DO3' and listing == reader.listing and reason in SECTION_TIMEOUTS:
                # The full Section 3 reader can take longer than the normal socket and transfer budgets.
                attempts.insert(index + 1, (listing, code, request_parent, SLOW_SECTION_SECONDS))
                extended = True
    return None, _gap(errors[0]['url'], 'section_listing', 'DOU section could not be validated',
                      section=section, attempts=errors)


def _gap(url, stage, reason, **details):
    return {'url': url, 'stage': stage, 'reason': reason, 'status': 'incomplete', **details}


def _add_section(result, date_value, section, listing_url, publications, seen):
    counts = Counter((item['section'], item['locator']['edition_number']) for item in publications)
    for (edition_section, number), count in sorted(counts.items()):
        result['editions'].append({'url': listing_url, 'date': date_value, 'section': edition_section,
                                   'edition_number': number, 'publication_count': count,
                                   'requested_section': section})
    for item in publications:
        identity = item['publication_id']
        if identity in seen:
            result['gaps'].append(_gap(listing_url, 'section_listing', 'Duplicate DOU publication across sections',
                                       section=section, publication_id=identity))
        else:
            result['publications'].append(item)
            seen.add(identity)


def scan_day(root_url: str, day: date, fetch, *, profile: dict) -> dict:
    """Walk the official root and enumerate every regular or advertised DOU edition on one date."""
    if not isinstance(root_url, str) or type(day) is not date or not callable(fetch) or not isinstance(profile, dict):
        raise ValueError('Official DOU root, date, fetch boundary and profile required')
    result = {'editions': [], 'publications': [], 'gaps': []}
    try:
        reader = _discover(root_url, fetch)
    except ValueError as error:
        result['gaps'].append(_gap(root_url, 'reader_discovery', str(error)))
        return result
    advertised = {}
    tags_url = reader.tags + '?' + urlencode({'date': day.isoformat()})
    try:
        advertised = _advertised(reader, tags_url, fetch)
    except ValueError as error:
        result['gaps'].append(_gap(tags_url, 'edition_flags', str(error)))
    parents = dict.fromkeys(PRIMARY, reader.url)
    parents.update((code, tags_url) for code in sorted(advertised) if advertised[code])
    todo, seen = list(parents), set()
    for section in todo:
        found, gap = _section(reader, day, section, parents[section], fetch)
        if gap:
            result['gaps'].append(gap)
            continue
        listing_url, flags, publications = found
        if advertised and flags != advertised:
            result['gaps'].append(_gap(listing_url, 'edition_flags',
                                       'DOU reader and exact-date edition flags disagree', section=section))
        # Either official response can identify an extra, even if the other response fails.
        for code in sorted(flags):
            if flags[code] and code not in parents and len(todo) < len(PRIMARY) + MAX_EXTRA_CODES:
                parents[code] = listing_url
                todo.append(code)
        _add_section(result, day.isoformat(), section, listing_url, publications, seen)
    return result
