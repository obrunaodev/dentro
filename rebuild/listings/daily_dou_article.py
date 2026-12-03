"""Read the literal body and certified starting locator of a DOU article."""
from datetime import datetime, timezone
from html.parser import HTMLParser
import re
from urllib.parse import parse_qs, urlsplit

from rebuild.core.text import normalized
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url
from rebuild.listings.range_dou import SLUG
from rebuild.listings.range_dou_pages import JOURNAL, POSITIVE_NUMBER, _locator


MAX_ARTICLE = 1024 * 1024
_ARTICLE_PREFIX = '/web/dou/-/'
_CONTAINERS = {'detalhes-dou', 'texto-dou', 'informacao-conteudo-dou'}
_BLOCKS = {'br', 'div', 'h1', 'h2', 'h3', 'h4', 'li', 'p', 'td', 'th', 'tr'}
_CERTIFIED_PATH = '/imprensa/jsp/visualiza/index.jsp'
_LABEL = 'Este conteúdo não substitui o publicado na versão certificada.'
_DETAILS = re.compile(r'Publicado em:\s*(\d{2}/\d{2}/\d{4})\s*\|\s*Edição:\s*([1-9][0-9]{0,3}(?:-[A-Z])?)\s*\|\s*'
                      r'Seção:\s*([123](?: - Extra [A-Z])?)\s*\|\s*Página:\s*(\d+)\s*Órgão:\s*(.+)')
_JOURNALS = {'1': '515', '2': '529', '3': str(JOURNAL), '1 - Extra F': '613'}


class _Article(HTMLParser):
    def __init__(self, raw):
        super().__init__(convert_charrefs=True)
        self.article_count = 0
        self.in_article = False
        self.finished = False
        self.certified_links = []
        self.hrefs = []
        self.parts = []
        self.current = None
        self.depth = 0
        self.feed(raw.decode('utf-8'))
        self.close()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'article' and values.get('id') == 'materia':
            self.article_count += 1
            self.in_article = True
        if tag == 'a' and values.get('id') == 'versao-certificada':
            self.certified_links.append(values.get('href', ''))
        if not self.in_article:
            return
        if self.current is not None:
            if tag in ('script', 'style', 'iframe', 'object', 'article') or 'hidden' in values:
                raise ValueError('Unexpected markup inside the official DOU article')
            self.depth += int(tag == 'div')
            if tag == 'a' and self.parts[-1][0] == 'texto-dou' and values.get('href'):
                self.hrefs.append(values['href'])
            if tag in _BLOCKS:
                self.current.append('\n')
        elif tag == 'div':
            classes = set((values.get('class') or '').split()) & _CONTAINERS
            if classes:
                if len(classes) != 1:
                    raise ValueError('Conflicting official DOU article containers')
                self.current, self.depth = [], 1
                self.parts.append((classes.pop(), self.current))

    def handle_endtag(self, tag):
        if not self.in_article:
            return
        if tag == 'article':
            if self.current is not None:
                raise ValueError('Unclosed official DOU article content')
            self.in_article = False
            self.finished = True
        elif self.current is not None:
            if tag in _BLOCKS:
                self.current.append('\n')
            if tag == 'div':
                self.depth -= 1
                if self.depth == 0:
                    self.current = None

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)

    def read(self):
        if (self.article_count != 1 or not self.finished or self.in_article or len(self.certified_links) != 1
                or [key for key, _ in self.parts] != ['detalhes-dou', 'texto-dou', 'informacao-conteudo-dou']):
            raise ValueError('One explicitly closed DOU article and certified page link are required')
        details, body, label = (''.join(parts) for _, parts in self.parts)
        details, label = (' '.join(text.split()) for text in (details, label))
        body = '\n'.join(' '.join(line.split()) for line in body.splitlines() if line.strip())
        locator = _DETAILS.fullmatch(details)
        if locator is None or label != _LABEL or not body:
            raise ValueError('Official DOU article detail, content or closure is unavailable')
        return locator.groups(), body, self.certified_links[0]


def article_hrefs(raw):
    """Read link attributes from the validated publication body, excluding page navigation."""
    article = _Article(raw)
    article.read()
    return article.hrefs


def _validate_link(link, day, page, section):
    parsed = urlsplit(link)
    query = parse_qs(parsed.query, keep_blank_values=True)
    journal = query.get('jornal', [])
    if (parsed.scheme not in ('http', 'https') or parsed.netloc != 'pesquisa.in.gov.br'
            or parsed.path != _CERTIFIED_PATH or parsed.fragment
            or query != {'data': [day], 'jornal': journal, 'pagina': [page]}
            or len(journal) != 1 or not POSITIVE_NUMBER.fullmatch(journal[0])
            or (section in _JOURNALS and journal[0] != _JOURNALS[section])):
        raise ValueError('DOU article certified link differs from its printed starting page')
    return journal[0]


def _section_label(publication):
    section = re.fullmatch(r'DO([123])(?:_EXTRA_([A-Z]))?', publication['section'])
    edition, page = (publication['locator'][key] for key in ('edition_number', 'page'))
    if section is None or not POSITIVE_NUMBER.fullmatch(page):
        raise ValueError('Unsupported DOU section or printed starting page')
    number, extra = section.groups()
    if extra is None and POSITIVE_NUMBER.fullmatch(edition):
        return number
    if extra is not None and edition.endswith('-' + extra) and POSITIVE_NUMBER.fullmatch(edition[:-2]):
        return f'{number} - Extra {extra}'
    raise ValueError('Unsupported DOU edition and section combination')


def listing_identity(publication):
    """Validate the fields that identify one listed DOU act, whichever listing supplied it."""
    if (type(publication) is not dict
            or any(not isinstance(publication.get(key), str) or not 1 <= len(publication[key]) <= limit
                   for key, limit in (('publication_id', 20), ('title', 500), ('issuer', 2048), ('date', 10)))
            or not isinstance(publication.get('section'), str) or type(publication.get('locator')) is not dict
            or any(not isinstance(publication['locator'].get(key), str) for key in ('edition_number', 'page'))):
        raise ValueError('Complete exact DOU listing identity is required')


def article_url(publication):
    """Validate the official article URL against the observed publication identity."""
    listing_identity(publication)
    url = publication.get('url')
    parsed = source_url(url)
    slug = SLUG.fullmatch(parsed.path.removeprefix(_ARTICLE_PREFIX))
    if (parsed.netloc != 'www.in.gov.br' or not parsed.path.startswith(_ARTICLE_PREFIX)
            or parsed.query or slug is None or slug[1] != publication['publication_id']
            or any(part in ('.', '..') for part in parsed.path.split('/'))):
        raise ValueError('Exact official DOU article URL and listing identity required')
    return url


def read_article_evidence(publication, day, receipt):
    """Return the exact listed article text, layout breaks and certified starting locator."""
    url = article_url(publication)
    required = {'requested_url', 'url', 'hops', 'content_type', 'retrieved_at', 'sha256', 'raw'}
    if type(receipt) is not dict or not required <= receipt.keys() or not isinstance(receipt['retrieved_at'], str):
        raise ValueError('Complete DOU article response required')
    raw = receipt['raw']
    if (receipt['requested_url'] != url or receipt['url'] != url
            or receipt['hops'] != [{'url': url, 'status': 200}] or receipt['content_type'] != 'text/html'
            or not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_ARTICLE or digest(raw) != receipt['sha256']):
        raise ValueError('Exact direct DOU article response required')
    acquired = datetime.fromisoformat(receipt['retrieved_at'])
    if acquired.tzinfo is None or acquired.utcoffset() != timezone.utc.utcoffset(acquired):
        raise ValueError('UTC DOU article acquisition timestamp required')
    details, body, link = _Article(raw).read()
    section = _section_label(publication)
    edition, page = (publication['locator'][key] for key in ('edition_number', 'page'))
    listed = (day.strftime('%d/%m/%Y'), edition, section, page, publication['issuer'])
    heading = normalized(publication['title'])
    if (not heading or not normalized(body[:len(publication['title']) + 32]).startswith(heading + ' ')
            or details != listed or publication['date'] != day.isoformat()):
        raise ValueError('Official DOU article differs from the exact listing')
    journal = _validate_link(link, details[0], page, section)
    return {'text': body, 'journal': journal, 'certified_url': link}


def read_article(publication, day, receipt):
    """Reparse the exact regular Section 3 article for the printed continuation reader."""
    article_url(publication)
    _locator(publication)
    return ' '.join(read_article_evidence(publication, day, receipt)['text'].split())
