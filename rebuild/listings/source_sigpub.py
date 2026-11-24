"""Verify dated search access for one municipal entity on a shared SIGPub publisher."""

from collections import defaultdict
from datetime import timedelta
import re
from urllib.parse import urlencode, urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.listings.range_http import retain
from rebuild.listings.scout_organizer import _ReferralHTML, _links, _text


_HOST = 'www.diariomunicipal.com.br'


class _SigpubHTML(_ReferralHTML):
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
    entities, circulation = defaultdict(list), defaultdict(set)
    for node in page.nodes:
        card = _card(node)
        if card is None:
            continue
        if 'materia-card__entidade' in node['attrs'].get('class', '').split():
            entities[id(card)].append(normalized(_text(node)))
        elif node['tag'] == 'dd' and normalized(_text(node['parents'][-1])).startswith('circulacao '):
            circulation[id(card)].update(dates(_text(node)))
    found = set()
    for node, url in _links(page, route['search_url']):
        parsed = urlsplit(url)
        card = _card(node)
        if (card is None or parsed.hostname != _HOST
                or not re.fullmatch(re.escape(article) + r'[a-fA-F0-9]{8}', parsed.path)
                or entities[id(card)] != [normalized(route['label'])]):
            continue
        stamps = circulation[id(card)]
        if len(stamps) == 1 and first <= next(iter(stamps)) <= last:
            found.add(url)
    return sorted(found)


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


def browse(route, first, last, evidence, deadline, fetch, *, start=1, limit=5):
    """Read bounded consecutive official listing pages and retain a continuation."""
    if first > last or not 1 <= start or not 1 <= limit <= 10:
        raise ValueError('Invalid SIGPub search window or page bounds')
    first, last = first.isoformat(), last.isoformat()
    listings, originals = [], set()
    for number in range(start, start + limit):
        query = _search(route, first, last, number)
        raw, page = _listing(query, deadline, fetch)
        listings.append({'url': query, 'sha256': retain(evidence, raw)})
        originals.update(_matches(page, route, first, last))
        next_urls = {url for node, url in _links(page, query)
                     if 'next' in node['attrs'].get('rel', '').split()}
        if not next_urls:
            return {'listings': listings, 'original_urls': sorted(originals), 'next_page': None}
        if next_urls != {_search(route, first, last, number + 1)}:
            raise ValueError('SIGPub continuation is outside the exact date and entity scope')
    return {'listings': listings, 'original_urls': sorted(originals), 'next_page': start + limit}


def qualify(route, today, evidence, deadline, fetch):
    """Require an in-scope dated result and a readable original public act."""
    result = browse(route, today - timedelta(days=30), today, evidence, deadline, fetch, limit=1)
    matches = result['original_urls']
    if not matches:
        raise ValueError('SIGPub entity has no verified dated result in the sample')
    original = fetch(matches[0], deadline)
    if original.status != 200 or original.url != matches[0] or not original.raw:
        raise ValueError('SIGPub original article unavailable')
    page = _SigpubHTML(original.raw.decode())
    if not any('materia' in node['attrs'].get('class', '').split() and normalized(_text(node))
               for node in page.nodes if len(_text(node)) <= 100000):
        raise ValueError('SIGPub original article body unverified')
    public = route['search_url'] + '?' + urlencode({'busca_avancada[entidade]': route['entity_id']})
    listing, = result['listings']
    return public, {**route, 'root': public, 'verification': 'sigpub_entity_and_dated_article',
                    'listing_url': listing['url'], 'listing_sha256': listing['sha256'],
                    'original_url': original.url, 'original_sha256': retain(evidence, original.raw)}
