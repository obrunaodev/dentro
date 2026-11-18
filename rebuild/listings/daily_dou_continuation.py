"""Acquire and recheck the complete printed continuation of one official DOU act."""
from dataclasses import asdict
import math
from datetime import date, datetime, timezone
import time

from rebuild.events.transport import fetch
from rebuild.institutions.source import digest
from rebuild.listings.daily_dou_article import MAX_ARTICLE, article_url, read_article
from rebuild.listings.daily_dou_literal import literal_proof as literal_proof
from rebuild.listings.daily_dou_page_scope import CLOSURE, MAX_TOKENS, check_join, printed_scope, printed_tokens, tokens, unique_anchors, windows
from rebuild.listings.range_dou_pages import _locator, capture_page
from rebuild.native.adapter import open_document


MAX_PAGES = 16
MAX_BYTES = 28 * 1024 * 1024
MAX_NATIVE_WORDS = 12000


def _receipt(receipt):
    stamp = datetime.fromisoformat(receipt['retrieved_at'])
    if stamp.tzinfo is None or stamp.utcoffset() != timezone.utc.utcoffset(stamp):
        raise ValueError('UTC DOU transport timestamp required')
    return {key: receipt[key] for key in ('requested_url', 'url', 'hops', 'content_type', 'retrieved_at', 'sha256')}


def _native_page(raw, deadline):
    with open_document(raw, deadline=deadline) as document:
        result = document.extract(1, deadline=deadline)
    if (result['page_count'] != 1 or result['state'] != 'native_candidate'
            or not 0 < len(result['words']) <= MAX_NATIVE_WORDS):
        raise ValueError('DOU printed continuation exceeds its native word boundary')
    return result['words']


def _capture_print(day, edition, first, article, deadline, fetcher, bodies):
    index = unique_anchors(article)
    result, native, previous = [], [], None
    total_size = sum(len(raw) for raw in bodies.values())
    for page in range(first, min(10000, first + MAX_PAGES)):
        receipt, _ = capture_page(day, edition, page, deadline, fetcher)
        checksum, raw = receipt['sha256'], receipt['raw']
        total_size += len(raw)
        if checksum in bodies or total_size > MAX_BYTES:
            raise ValueError('DOU printed pages duplicate a digest or exceed the article byte limit')
        words = _native_page(raw, deadline)
        lexemes, positions = printed_tokens(words)
        scope = printed_scope(article, index, lexemes, positions, page == first)
        if previous:
            check_join(article, previous[0], previous[1], scope, lexemes)
        previous = scope, lexemes
        record = {'page': len(result) + 1, 'printed_page': page, 'sha256': checksum,
                  'receipt': _receipt(receipt), 'scope': asdict(scope)}
        result.append(record)
        native.append(words)
        bodies[checksum] = raw
        if scope.closure:
            return result, native
    raise ValueError('DOU article closure exceeds the printed continuation limit')


def capture(publication, day, deadline, fetcher=fetch):
    """Bind one exact official DOU article to the consecutive pages from heading to closure."""
    if (type(day) is not date or not callable(fetcher) or type(deadline) not in (int, float)
            or not math.isfinite(deadline) or deadline <= time.monotonic()):
        raise ValueError('One exact DOU date and bounded transport required')
    url = article_url(publication)
    edition, first = _locator(publication)
    if publication['date'] != day.isoformat() or not isinstance(publication.get('listing_url'), str):
        raise ValueError('An exact dated DOU listing is required')
    receipt = fetcher(url, [url], deadline, max_bytes=MAX_ARTICLE)
    text = read_article(publication, day, receipt)
    article = tokens(text)
    if not CLOSURE <= len(article) <= MAX_TOKENS:
        raise ValueError('DOU article exceeds its logical word boundary')
    if sum(phrase == article[-CLOSURE:] for _, phrase in windows(article, CLOSURE)) != 1:
        raise ValueError('Unique closing phrase required within the logical DOU article')
    bodies = {receipt['sha256']: receipt['raw']}
    pages, native = _capture_print(day, edition, first, article, deadline, fetcher, bodies)
    listing = {key: publication[key] for key in ('publication_id', 'url', 'date', 'section', 'listing_url',
                                                 'title', 'issuer', 'locator')}
    manifest = {'version': 1, 'source': 'dou', 'listing': listing, 'article': _receipt(receipt),
                'text_sha256': digest(text.encode()), 'edition': edition, 'section': '3',
                'page_count': len(pages), 'pages': pages}
    return {'source': 'dou', 'date': day.isoformat(), 'publication_id': publication['publication_id'],
            'title': publication['title'], 'listing_url': publication['listing_url'], 'source_url': url,
            'gazette_url': pages[0]['receipt']['url'], 'agency': publication['issuer'],
            'publisher_kind': 'diario_oficial_da_uniao', 'manifest': manifest,
            'article_text': text, 'native_words': native}, bodies


def replay(manifest, bodies, *, deadline=None):
    """Recreate the exact article-owned intervals from retained hashed official bodies."""
    if (type(manifest) is not dict or type(bodies) is not dict or type(manifest.get('listing')) is not dict):
        raise ValueError('A DOU printed manifest and retained body map are required')
    pages = manifest.get('pages')
    if (type(pages) is not list or not 1 <= len(pages) <= MAX_PAGES
            or manifest.get('page_count') != len(pages) or any(type(page) is not dict for page in pages)):
        raise ValueError('A bounded DOU printed manifest is required')
    trail = [manifest.get('article'), *(page.get('receipt') for page in pages)]
    if any(type(receipt) is not dict or any(not isinstance(receipt.get(key), str) for key in ('url', 'sha256'))
           for receipt in trail):
        raise ValueError('Complete DOU printed manifest receipts are required')
    if len({receipt['url'] for receipt in trail}) != len(trail):
        raise ValueError('DOU printed manifest contains duplicate official URLs')
    retained = {receipt['url']: receipt for receipt in trail}

    def read(url, allowed, _, *, max_bytes):
        receipt = retained.get(url)
        raw = bodies.get(receipt['sha256']) if receipt else None
        if allowed != [url] or not isinstance(raw, bytes) or not 0 < len(raw) <= max_bytes:
            raise ValueError('Exact retained DOU body missing or outside its acquisition boundary')
        return {**receipt, 'raw': raw}

    listing = manifest['listing']
    until = time.monotonic() + 60 if deadline is None else deadline
    article_url(listing)
    candidate, _ = capture(listing, date.fromisoformat(listing['date']), until, read)
    if candidate['manifest'] != manifest:
        raise ValueError('Replayed DOU continuation differs from the retained manifest')
    return candidate
