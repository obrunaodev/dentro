"""Acquire and recheck the complete printed continuation of one official DOU act."""
from dataclasses import asdict
import math
from datetime import date, datetime, timezone
import time

from rebuild.events.transport import fetch
from rebuild.core.encoding import digest
from rebuild.core.text import normalized
from rebuild.listings.daily_dou_article import MAX_ARTICLE, article_url, listing_identity, read_article
from rebuild.listings.daily_dou_literal import literal_proof as literal_proof
from rebuild.listings.daily_dou_page_scope import (CLOSURE, MAX_TOKENS, PrintedScope, check_join, closing_phrase,
                                                   held_closure, printed_scope, printed_tokens, tokens,
                                                   unique_anchors)
from rebuild.listings.range_dou_pages import _locator, capture_page
from rebuild.listings import inlabs_listing
from rebuild.listings.range_inlabs import parse
from rebuild.native.adapter import open_document


# The longest act measured so far, Edital Específico 13/CNU of 2026-11-26 (a results list), is printed on 58 pages
# holding 10.6 MiB of PDF.
MAX_PAGES = 64
# Consecutive pages a table can fill without a phrase INLABS reads in the same order (14/2026 of 2026-11-27: one).
MAX_UNPLACED = 2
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


def _record(number, printed_page, checksum, receipt, scope):
    return {'page': number, 'printed_page': printed_page, 'sha256': checksum, 'receipt': _receipt(receipt),
            'scope': asdict(scope)}


def _own_held(result, native, unplaced, start, stop, closes):
    # A held page owns the article words between the placed pages around it, or from the last placed page to the
    # act's end when the held pages close it; the last of those carries the closure.
    for position, (number, checksum, receipt, words, lexemes) in enumerate(unplaced, 1):
        owned = PrintedScope(start, stop, 0, len(lexemes), 0, len(words), closes and position == len(unplaced))
        result.append(_record(len(result) + 1, number, checksum, receipt, owned))
        native.append(words)


def _capture_print(day, edition, first, article, deadline, fetcher, bodies, others):
    index, closing = unique_anchors(article, others), closing_phrase(article, others)
    result, native, previous, unplaced = [], [], None, []
    total_size = sum(len(raw) for raw in bodies.values())
    for page in range(first, min(10000, first + MAX_PAGES)):
        receipt, _ = capture_page(day, edition, page, deadline, fetcher)
        checksum, raw = receipt['sha256'], receipt['raw']
        total_size += len(raw)
        if checksum in bodies or total_size > MAX_BYTES:
            raise ValueError('DOU printed pages duplicate a digest or exceed the article byte limit')
        words = _native_page(raw, deadline)
        lexemes, positions = printed_tokens(words)
        scope = printed_scope(article, index, lexemes, positions, page == first,
                              previous[0].article_stop if previous else None, words, closing)
        if scope is None:
            if len(unplaced) == MAX_UNPLACED:
                raise ValueError('DOU printed page does not establish its place in the exact article')
            unplaced.append((page, checksum, receipt, words, lexemes))
            bodies[checksum] = raw
            left, left_lexemes = previous
            if held_closure(article, left.article_stop, left_lexemes[left.print_stop:],
                            tuple(item[4] for item in unplaced)):
                _own_held(result, native, unplaced, left.article_stop, len(article), True)
                return result, native
            continue
        if previous:
            check_join(article, previous[0], previous[1], scope, lexemes, tuple(item[4] for item in unplaced))
            _own_held(result, native, unplaced, previous[0].article_stop, scope.article_start, False)
        result.append(_record(len(result) + 1, page, checksum, receipt, scope))
        native.append(words)
        unplaced = []
        previous = scope, lexemes
        bodies[checksum] = raw
        if scope.closure:
            return result, native
    raise ValueError('DOU article closure exceeds the printed continuation limit')


def _listed(publication, day, deadline, fetcher):
    if (type(day) is not date or not callable(fetcher) or type(deadline) not in (int, float)
            or not math.isfinite(deadline) or deadline <= time.monotonic()):
        raise ValueError('One exact DOU date and bounded transport required')
    edition, first = _locator(publication)
    # An INLABS-listed act has no article address; its address is the page viewer's for its first printed page.
    if str(publication.get('publication_id', '')).startswith(inlabs_listing.PREFIX):
        url = inlabs_listing.viewer_url(day, first)
        if publication.get('url') != url or publication['publication_id'] != inlabs_listing.PREFIX + str(
                publication.get('id_materia')):
            raise ValueError('Exact INLABS listing identity and page address required')
    else:
        url = article_url(publication)
    if publication['date'] != day.isoformat() or not isinstance(publication.get('listing_url'), str):
        raise ValueError('An exact dated DOU listing is required')
    return url, edition, first


def _bind(publication, day, deadline, fetcher, text, bodies, origin, others=()):
    """Bind the act's text to the consecutive printed pages from heading to closure."""
    url, edition, first = _listed(publication, day, deadline, fetcher)
    article = tokens(text)
    if not CLOSURE <= len(article) <= MAX_TOKENS:
        raise ValueError('DOU article exceeds its logical word boundary')
    pages, native = _capture_print(day, edition, first, article, deadline, fetcher, bodies, others)
    listing = {key: publication[key] for key in ('publication_id', 'url', 'date', 'section', 'listing_url',
                                                 'title', 'issuer', 'locator')}
    # Version 1 read the text from the DOU article page; version 2 reads it from the INLABS XML.
    manifest = {'version': 2 if 'inlabs' in origin else 1, 'source': 'dou', 'listing': listing, **origin,
                'text_sha256': digest(text.encode()), 'edition': edition, 'section': '3',
                'page_count': len(pages), 'pages': pages}
    return {'source': 'dou', 'date': day.isoformat(), 'publication_id': publication['publication_id'],
            'title': publication['title'], 'listing_url': publication['listing_url'], 'source_url': url,
            'gazette_url': pages[0]['receipt']['url'], 'agency': publication['issuer'],
            'publisher_kind': 'diario_oficial_da_uniao', 'manifest': manifest,
            'article_text': text, 'native_words': native}, bodies


def capture(publication, day, deadline, fetcher=fetch):
    """Bind one exact official DOU article to the consecutive pages from heading to closure."""
    url, _, _ = _listed(publication, day, deadline, fetcher)
    receipt = fetcher(url, [url], deadline, max_bytes=MAX_ARTICLE)
    text = read_article(publication, day, receipt)
    return _bind(publication, day, deadline, fetcher, text, {receipt['sha256']: receipt['raw']},
                 {'article': _receipt(receipt)})


def _inlabs_text(publication, day, inlabs):
    raw = inlabs.get('raw') if type(inlabs) is dict else None
    if not isinstance(raw, bytes) or digest(raw) != inlabs.get('sha256') or inlabs.get('section') != 'DO3':
        raise ValueError('An exact retained INLABS Section 3 file is required')
    edition, first = _locator(publication)
    acts = parse(raw, day, 'DO3')[0]
    found = [act for act in acts if act.id_materia == inlabs.get('id_materia')]
    if len(found) != 1 or found[0].edition != str(edition) or found[0].pages[0] != first:
        raise ValueError('INLABS act differs from the exact listing')
    text = ' '.join(found[0].text.split())
    # The same opening rule as the article page: the text starts with the listed title.
    heading = normalized(publication['title'])
    if not heading or not normalized(text[:len(publication['title']) + 32]).startswith(heading + ' '):
        raise ValueError('INLABS act does not open with the listed title')
    return text, found[0], tuple(tokens(other.text) for other in acts if other.id_materia != found[0].id_materia)


def capture_inlabs(publication, day, deadline, fetcher, inlabs, *, section_anchors=True):
    """Bind one DOU act, read from its stored INLABS section file, to the consecutive printed pages."""
    text, act, others = _inlabs_text(publication, day, inlabs)
    if not section_anchors:
        others = ()
    origin = {'inlabs': {'section': 'DO3', 'id_materia': act.id_materia, 'sha256': inlabs['sha256'],
                         'url': inlabs['url'], 'retrieved_at': inlabs['retrieved_at'], 'parts': list(act.parts)}}
    return _bind(publication, day, deadline, fetcher, text, {inlabs['sha256']: inlabs['raw']}, origin, others)


def replay(manifest, bodies, *, deadline=None):
    """Recreate the exact article-owned intervals from retained hashed official bodies (manifest version 1 or 2)."""
    if (type(manifest) is not dict or type(bodies) is not dict or type(manifest.get('listing')) is not dict):
        raise ValueError('A DOU printed manifest and retained body map are required')
    pages = manifest.get('pages')
    if (type(pages) is not list or not 1 <= len(pages) <= MAX_PAGES
            or manifest.get('page_count') != len(pages) or any(type(page) is not dict for page in pages)):
        raise ValueError('A bounded DOU printed manifest is required')
    inlabs = manifest.get('inlabs') if manifest.get('version') == 2 else None
    if manifest.get('version') == 2 and (type(inlabs) is not dict or not isinstance(inlabs.get('sha256'), str)):
        raise ValueError('A version 2 DOU manifest needs its INLABS source')
    # Version 2 has no article page: its text is re-read from the retained INLABS file.
    trail = [*([] if inlabs else [manifest.get('article')]), *(page.get('receipt') for page in pages)]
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
    listing_identity(listing)
    if listing['publication_id'].startswith(inlabs_listing.PREFIX):
        if not inlabs:
            raise ValueError('An INLABS-listed DOU act replays only from its version 2 INLABS source')
        # The stored listing leaves out idMateria, which the INLABS source names; _listed then checks that it
        # matches the publication id and that the address is the viewer's for the first printed page.
        listing = {**listing, 'id_materia': inlabs.get('id_materia')}
    else:
        article_url(listing)
    day = date.fromisoformat(listing['date'])
    if inlabs:
        source = {**inlabs, 'raw': bodies.get(inlabs['sha256'])}
        try:
            candidate, _ = capture_inlabs(listing, day, until, read, source)
        except ValueError:
            candidate = None
        if candidate is None or candidate['manifest'] != manifest:
            # Manifests bound before release-20261202g anchored on phrases unique within the act alone, which
            # can place a page differently or not at all under the section rule.
            candidate, _ = capture_inlabs(listing, day, until, read, source, section_anchors=False)
    else:
        candidate, _ = capture(listing, day, until, read)
    if candidate['manifest'] != manifest:
        raise ValueError('Replayed DOU continuation differs from the retained manifest')
    return candidate
