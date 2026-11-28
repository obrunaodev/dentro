"""Verify dated search access for one municipal entity on a shared SIGPub publisher."""

from collections import defaultdict
from datetime import timedelta
from html.parser import HTMLParser
import re
from urllib.parse import urlencode, urlsplit

from rebuild.core.text import dates, normalized
from rebuild.listings.range_http import retain
from rebuild.core.html import ReferralHTML, node_text, resolved_links


_HOST = 'www.diariomunicipal.com.br'


class _SigpubHTML(ReferralHTML):
    def handle_starttag(self, tag, attrs):
        # The outer section repeats a cosmetic class. Keep article and link attributes strict.
        if tag == 'section' and sum(key == 'class' for key, _ in attrs) > 1:
            attrs = [(key, value) for key, value in attrs if key != 'class']
        super().handle_starttag(tag, attrs)


def _card(node):
    return next((parent for parent in reversed(node['parents'])
                 if parent['tag'] in ('article', 'li')
                 and 'materia-card' in parent['attrs'].get('class', '').split()), None)


def _matches(page, route, first, last):
    search = urlsplit(route['search_url'])
    article = search.path.removesuffix('/pesquisar') + '/materia/'
    entities, circulation, identifiers = defaultdict(list), defaultdict(set), defaultdict(set)
    for node in page.nodes:
        card = _card(node)
        if card is None:
            continue
        if 'materia-card__entidade' in node['attrs'].get('class', '').split():
            entities[id(card)].append(normalized(node_text(node)))
        elif node['tag'] == 'dd':
            field = normalized(node_text(node['parents'][-1]))
            if field.startswith('circulacao '):
                circulation[id(card)].update(dates(node_text(node)))
            elif field.startswith('codigo identificador '):
                identifiers[id(card)].add(node_text(node))
    found, matched_cards = set(), set()
    for node, url in resolved_links(page, route['search_url']):
        parsed = urlsplit(url)
        card = _card(node)
        if (card is None or parsed.hostname != _HOST
                or parsed.query or not re.fullmatch(re.escape(article) + r'[A-Za-z0-9]{8,32}', parsed.path)
                or entities[id(card)] != [normalized(route['label'])]):
            continue
        code = parsed.path.rsplit('/', 1)[1]
        printed = identifiers[id(card)]
        # Older cards omit the code field. Only their original eight-hex URL format is self-identifying.
        if (printed and printed != {code}) or (not printed and not re.fullmatch(r'[a-fA-F0-9]{8}', code)):
            continue
        stamps = circulation[id(card)]
        if len(stamps) == 1 and first <= next(iter(stamps)) <= last:
            found.add(url)
            matched_cards.add(id(card))
    return found, matched_cards


def _search(route, first, last, page):
    search, entity = route['search_url'], route['entity_id']
    parsed = urlsplit(search)
    if (parsed.scheme != 'https' or parsed.netloc != _HOST or
            not re.fullmatch(r'/[a-z0-9-]+/pesquisar', parsed.path) or parsed.query or parsed.fragment
            or not re.fullmatch(r'[1-9][0-9]{0,11}', entity)):
        raise ValueError('SIGPub candidate does not identify a supported publisher entity')
    return search + '?' + urlencode({'busca_avancada[entidade]': entity,
                                     'busca_avancada[dataInicio]': first,
                                     'busca_avancada[dataFim]': last, 'busca_avancada[pagina]': page})


def _listing(query, deadline, fetch):
    response = fetch(query, deadline)
    if response.status != 200 or response.url != query:
        raise ValueError('SIGPub dated search unavailable')
    return response.raw, _SigpubHTML(response.raw.decode())


def _confirm_listing(page, route, first, last, number, matched_cards):
    selected = {node_text(node) for node in page.nodes if node['tag'] == 'option'
                and node['attrs'].get('value') == route['entity_id'] and 'selected' in node['attrs']}
    fields = {node['attrs'].get('name'): node['attrs'].get('value')
              for node in page.nodes if node['tag'] == 'input'}
    expected = {'busca_avancada[dataInicio]': first, 'busca_avancada[dataFim]': last,
                'busca_avancada[pagina]': str(number)}
    if ({normalized(label) for label in selected} != {normalized(route['label'])}
            or any(fields.get(key) != value for key, value in expected.items())):
        raise ValueError('SIGPub search form did not confirm the exact entity and dates')
    cards = {id(node) for node in page.nodes if node['tag'] in ('article', 'li')
             and 'materia-card' in node['attrs'].get('class', '').split()}
    empty = any('busca-avancada__aviso' in node['attrs'].get('class', '').split()
                and normalized(node_text(node)).startswith('nenhuma materia encontrada com esses filtros')
                for node in page.nodes)
    if cards != matched_cards or not cards and (not empty or number != 1):
        raise ValueError('SIGPub search response has unverified result cards')


def browse(route, first, last, evidence, deadline, fetch, *, start=1, limit=5, strict=False):
    """Read bounded consecutive official listing pages and retain a continuation."""
    if first > last or not 1 <= start or not 1 <= limit <= 10:
        raise ValueError('Invalid SIGPub search window or page bounds')
    first, last = first.isoformat(), last.isoformat()
    listings, origins = [], {}
    for number in range(start, start + limit):
        query = _search(route, first, last, number)
        raw, page = _listing(query, deadline, fetch)
        listings.append({'url': query, 'sha256': retain(evidence, raw)})
        urls, cards = _matches(page, route, first, last)
        if strict:
            _confirm_listing(page, route, first, last, number, cards)
        for original in urls:
            origins.setdefault(original, query)
        next_urls = {url for node, url in resolved_links(page, query)
                     if 'next' in node['attrs'].get('rel', '').split()}
        if not next_urls:
            return {'listings': listings, 'original_urls': sorted(origins), 'origins': origins, 'next_page': None}
        if next_urls != {_search(route, first, last, number + 1)}:
            raise ValueError('SIGPub continuation is outside the exact date and entity scope')
    return {'listings': listings, 'original_urls': sorted(origins), 'origins': origins, 'next_page': start + limit}


def qualify(route, today, evidence, deadline, fetch):
    """Require an in-scope dated result and a readable original public act."""
    for first, last in ((today - timedelta(days=30), today),
                        (today - timedelta(days=90), today - timedelta(days=31))):
        result = browse(route, first, last, evidence, deadline, fetch, limit=1)
        matches = result['original_urls']
        if matches:
            break
    if not matches:
        raise ValueError('SIGPub entity has no verified dated result in the sample')
    # One unavailable article is insufficient to rule out the publisher route.
    for url in matches[:3]:
        try:
            original = fetch(url, deadline)
            original_text(original, url)
            break
        except (OSError, ValueError) as error:
            failure = error
    else:
        raise ValueError(str(failure)) from failure
    public = route['search_url'] + '?' + urlencode({'busca_avancada[entidade]': route['entity_id']})
    listing, = result['listings']
    return public, {**route, 'root': public, 'verification': 'sigpub_entity_and_dated_article',
                    'sample_from': first.isoformat(), 'sample_through': last.isoformat(),
                    'listing_url': listing['url'], 'listing_sha256': listing['sha256'],
                    'original_url': original.url, 'original_sha256': retain(evidence, original.raw)}


class _OriginalArticle(HTMLParser):
    """Read article text without building a DOM for every cell in large annexes."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tag = None
        self.depth = 0
        self.ignored = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if self.ignored:
            return
        if tag in ('script', 'style'):
            self.ignored = tag
        elif self.tag == tag:
            self.depth += 1
        elif self.tag is None:
            classes = {value for key, value in attrs if key == 'class' and value}
            if any('materia' in value.split() for value in classes):
                if len(classes) != 1:
                    raise ValueError('SIGPub original article has conflicting body markers')
                self.tag, self.depth = tag, 1

    def handle_endtag(self, tag):
        if self.ignored:
            if tag == self.ignored:
                self.ignored = None
        elif tag == self.tag:
            self.depth -= 1
            if not self.depth:
                self.tag = None

    def handle_data(self, data):
        if self.tag and not self.ignored:
            self.parts.append(data)


def original_text(original, expected_url):
    """Return text from a readable original publisher article at its exact URL."""
    if original.status != 200 or original.url != expected_url or not original.raw:
        raise ValueError('SIGPub original article unavailable')
    if len(original.raw) > 3 * 1024 * 1024:
        raise ValueError('SIGPub original exceeds article byte limit')
    page = _OriginalArticle()
    page.feed(original.raw.decode())
    page.close()
    text = ' '.join(' '.join(page.parts).split())
    if page.depth or not text:
        raise ValueError('SIGPub original article body unverified')
    return text
