"""Bind organizer referrals to the edital in the same official notice or table row."""
from collections import defaultdict, deque
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import normalized
from rebuild.core.urls import canonical_url

_EDICT = re.compile(r'\bedita(?:l|is)\b', re.I)
_ORGANIZER = re.compile(r'\b(?:banca|organizador[ae]?)\b', re.I)
_NOTICE = re.compile(r'concurso|edita(?:l|is)|certame', re.I)


class _ReferralHTML(ListingHTML):
    def handle_starttag(self, tag, attrs):
        # Cosmetic classes on publisher buttons have no role in anchor proof.
        if tag == 'button':
            attrs = [(name, value) for name, value in attrs if name != 'class']
        super().handle_starttag(tag, attrs)


def _parse_referral_html(raw, parser=_ReferralHTML):
    meta = re.search(rb'<meta\s+charset=["\']?([a-z0-9-]+)', raw[:4096], re.I)
    encoding = meta[1].decode().lower() if meta else 'utf-8'
    if encoding not in ('utf-8', 'iso-8859-1', 'windows-1252'):
        raise ValueError('Unsupported official HTML charset')
    return parser(raw.decode(encoding))


def _text(node):
    return ' '.join(' '.join(node['text']).split())


def _links(html, base):
    for link in html.links:
        try:
            target = canonical_url(link['attrs']['href'], base)
        except (TypeError, ValueError):
            continue
        yield link, target


def _table_pairs(html, links):
    headers = {}
    cells = defaultdict(list)
    cell_links = defaultdict(set)
    for node in html.nodes:
        if node['tag'] in ('td', 'th') and node['parents'] and node['parents'][-1]['tag'] == 'tr':
            cells[id(node['parents'][-1])].append(node)
    for link, url in links:
        cell = next((parent for parent in reversed(link['parents']) if parent['tag'] in ('td', 'th')), None)
        if cell is not None:
            cell_links[id(cell)].add(url)
    for row in (node for node in html.nodes if node['tag'] == 'tr'):
        columns = cells[id(row)]
        table = next((parent for parent in reversed(row['parents']) if parent['tag'] == 'table'), None)
        if table is None or not columns:
            continue
        table_id = id(table)
        if any(set(cell['attrs']) & {'colspan', 'rowspan'} for cell in columns):
            headers.pop(table_id, None)
            continue
        edital = [i for i, cell in enumerate(columns) if _EDICT.search(_text(cell))]
        banca = [i for i, cell in enumerate(columns) if _ORGANIZER.search(_text(cell))]
        if len(edital) == len(banca) == 1 and edital != banca and not any(cell_links[id(c)] for c in columns):
            headers[table_id] = (len(columns), edital[0], banca[0])
        if table_id in headers:
            width, first, second = headers[table_id]
            if len(columns) == width:
                yield cell_links[id(columns[first])], cell_links[id(columns[second])]


def _article_pairs(links):
    articles = defaultdict(list)
    for link, url in links:
        article = next((parent for parent in reversed(link['parents']) if parent['tag'] == 'article'), None)
        if article is not None:
            articles[id(article)].append((link, url))
    for entries in articles.values():
        yield ({url for link, url in entries if _EDICT.search(_text(link))},
               {url for link, url in entries if _ORGANIZER.search(_text(link))})


def _bindings(html, base, root_host):
    links = list(_links(html, base))
    pairs = defaultdict(set)
    for editais, organizers in (*_table_pairs(html, links), *_article_pairs(links)):
        if len(editais) == len(organizers) == 1:
            edital, = editais
            organizer, = organizers
            parts = urlsplit(organizer)
            if edital != organizer and parts.hostname != root_host and (parts.path != '/' or parts.query):
                pairs[edital].add(organizer)
    return {edital: next(iter(urls)) for edital, urls in pairs.items() if len(urls) == 1}


_DETAIL = {'saiba mais', 'mais informacoes'}
_OPENING_CITATION = re.compile(
    r'edital n[º°o.]*\s*\d{1,6},? de \d{2}/\d{2}/\d{4},? publicado no '
    r'(?:diario oficial|do[a-z]{1,5})\b', re.I)


def _host(url):
    return urlsplit(url).hostname.removeprefix('www.')


def _details_routes(html, index):
    links = list(_links(html, index))
    labeled = {id(node['parents'][-1]) for node in html.nodes if node['tag'] == 'label'
               and node['parents'] and normalized(_text(node)) == 'banca'}
    groups = defaultdict(list)
    for node, url in links:
        for parent in node['parents']:
            if parent['tag'] in ('article', 'div', 'tr'):
                groups[id(parent)].append((node, url))
    for node, details in links:
        if (normalized(_text(node)) not in _DETAIL or details == index
                or _host(details) != _host(index)):
            continue
        for parent in reversed(node['parents']):
            entries = groups.get(id(parent), ())
            organizers = {url for link, url in entries if _host(url) != _host(index)
                          and (urlsplit(url).path != '/' or urlsplit(url).query)
                          and (_ORGANIZER.search(_text(link)) or any(
                              id(ancestor) in labeled for ancestor in link['parents']))}
            if organizers:
                details_urls = {url for link, url in entries if normalized(_text(link)) in _DETAIL}
                if len(organizers) == 1 and details_urls == {details}:
                    yield details, organizers.pop()
                break


def _detail_referrals(html, index, path, fetch, deadline):
    seen = set()
    for details, event in _details_routes(html, index):
        if details in seen:
            continue
        if len(seen) >= 6:
            break
        seen.add(details)
        try:
            page = fetch(details, deadline)
            if page.status != 200 or page.url != details:
                continue
            listing = _parse_referral_html(page.raw)
        except (OSError, ValueError):
            continue
        originals = {url for node, url in _links(listing, details)
                     if _OPENING_CITATION.match(normalized(_text(node)))}
        opening = any('concurso publico para o provimento' in normalized(_text(node))
                      for node in listing.nodes if node['tag'] in ('p', 'h1', 'h2', 'h3')
                      and len(_text(node)) < 10000)
        if len(originals) == 1 and opening:
            yield originals.pop(), event, (*path, page)


def referrals(reference, known, fetch, deadline):
    """Follow up to six same-host listing and notice pages from the verified root."""
    host = urlsplit(reference).hostname
    pending, seen = deque([(reference, (), 0)]), {reference}
    while pending:
        url, chain, depth = pending.popleft()
        if url == reference:
            page = known
        else:
            try:
                page = fetch(url, deadline)
            except (OSError, ValueError):
                continue
        if page.status != 200 or page.url != url:
            continue
        try:
            html = _parse_referral_html(page.raw)
        except ValueError:
            continue
        path = (*chain, page)
        for edital, organizer in _bindings(html, url, host).items():
            yield edital, organizer, path
        yield from _detail_referrals(html, url, path, fetch, deadline)
        if depth == 2:
            continue
        for link, target in _links(html, url):
            parts = urlsplit(target)
            if len(seen) >= 7:
                break
            if (target not in seen and parts.hostname == host and not parts.path.lower().endswith('.pdf')
                    and _NOTICE.search(_text(link)+' '+parts.path)):
                pending.append((target, path, depth+1))
                seen.add(target)

class _OrganizerHostLink(HTMLParser):
    def __init__(self, base, host):
        super().__init__()
        self.base, self.host, self.found = base, host, False

    def handle_starttag(self, tag, attrs):
        if tag != 'a' or self.found:
            return
        try:
            target = canonical_url(dict(attrs).get('href'), self.base)
        except ValueError:
            return
        self.found = urlsplit(target).hostname == self.host


def edital_corroborates(page, organizer):
    """Check that the exact linked edital also refers to the organizer's host."""
    content_type = page.headers.get('content-type', '')
    if page.status != 200 or not content_type.lower().startswith('text/html'):
        return False
    charset = re.search(r'charset=["\']?([\w-]+)', content_type, re.I)
    encoding = charset[1].lower() if charset else 'utf-8'
    if encoding not in ('utf-8', 'iso-8859-1', 'windows-1252'):
        return False
    parser = _OrganizerHostLink(page.url, urlsplit(organizer).hostname)
    parser.feed(page.raw.decode(encoding, errors='replace'))
    parser.close()
    return parser.found
