"""Acquire one date of original acts from a verified SIGPub entity route."""

from urllib.parse import urlencode, urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings import daily_store, source_sigpub
from rebuild.listings.range_content import PUBLICATION
from rebuild.listings.range_http import retain
from rebuild.listings.scope_policy import applicable


def enroll(connection, scope, first_day, lookback, *, only_url=None, window=None):
    """Schedule only publisher routes previously qualified for this exact scope."""
    from rebuild.listings.source_url_registry import current

    if (not applicable(scope) or not scope.startswith('municipal:')
            or type(lookback) is not int or not 1 <= lookback <= 31):
        raise ValueError('A municipal scope and 1–31 day lookback are required')
    schedules = []
    for kind, url, evidence in current(connection, scope):
        if (kind != 'diario' or evidence.get('verification') != 'sigpub_entity_and_dated_article'
                or only_url is not None and url != only_url):
            continue
        route = {key: evidence[key] for key in ('search_url', 'label', 'entity_id')}
        if search_root(route) != url:
            raise ValueError('SIGPub registry evidence disagrees with the scheduled route')
        identity = 'sigpub-' + digest(canonical([scope, url]))[:40]
        root = {'id': identity, 'kind': 'publication_directory', 'scope': scope,
                'branch': scope.split(':')[1]}
        profile = {'adapter': 'sigpub', 'hosts': [urlsplit(url).hostname], 'entity_route': route,
                   'resume_public_pages': True}
        target = {'root': root, 'url': url, 'profile': profile, 'lookback': lookback}
        schedules.append(daily_store.enroll(connection, 'range', identity, target, first_day, window=window, proof=evidence))
    return schedules


def search_root(route):
    """Build the exact persisted root for a single publisher entity."""
    return route['search_url'] + '?' + urlencode({'busca_avancada[entidade]': route['entity_id']})


def scan(root, day, fetch, profile, deadline, *, listing_page=None):
    """Follow scoped search results and retain readable original text with evidence."""
    route = profile['entity_route']
    if root != search_root(route):
        raise ValueError('SIGPub scan disagrees with the verified entity root')
    fetch(root)
    result = {'editions': [], 'publications': [], 'gaps': [], 'original_documents': []}

    def search(url, _deadline):
        return fetch(url, parent=root)

    listings, origins, next_page = [], {}, 1 if listing_page is None else listing_page
    for _ in range(5 if listing_page is None else 1):
        try:
            page = source_sigpub.browse(route, day, day, fetch.directory, deadline, search,
                                        start=next_page, limit=1, strict=True)
        except (OSError, ValueError) as error:
            result['gaps'].append({'url': root, 'date': day.isoformat(), 'page': next_page,
                                   'reason': str(error)[:240]})
            break
        listings.extend(page['listings'])
        for url, parent in page['origins'].items():
            origins.setdefault(url, parent)
        next_page = page['next_page']
        if next_page is None:
            break
    result['archive_coverage'] = [{'date': day.isoformat(), 'pages': listings, 'next_page': next_page}]
    if next_page is not None and not result['gaps']:
        result['gaps'].append({'url': root, 'date': day.isoformat(), 'reason': 'sigpub_more_listing_pages'})
    for url, parent in sorted(origins.items()):
        try:
            article = fetch(url, parent=parent)
            text = source_sigpub.original_text(article, url)
        except (OSError, ValueError) as error:
            result['gaps'].append({'url': url, 'date': day.isoformat(), 'reason': str(error)[:240]})
            continue
        source = {'url': url, 'date': day.isoformat(), 'kind': 'html_article',
                  'document_sha256': retain(fetch.directory, article.raw),
                  'text_sha256': retain(fetch.directory, text.encode())}
        result['original_documents'].append(source)
        if any(PUBLICATION.search(normalized(text[start:start + 32064]))
               for start in range(0, len(text), 32000)):
            result['publications'].append(source)
    return result
