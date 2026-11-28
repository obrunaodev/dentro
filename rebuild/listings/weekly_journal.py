"""Read first-party municipal weekly journals distributed as dated WordPress posts."""
from datetime import date, datetime, timedelta
import re
from urllib.parse import urlsplit

from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.core.encoding import digest
from rebuild.inventory.municipal_portals import issuer_in_title
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_content import _pdf_text
from rebuild.transport.http import MAX_RESPONSE
from rebuild.transport.bodies import retain


FORMAT = 'wordpress_weekly_journal'
_NUMBER = re.compile(r'semanario (?:oficial|digital)\s*[-–—]?\s*(?:ed\.|edicao)\s*([1-9][0-9]{0,7})')


def _text(node):
    return normalized(' '.join(node['text']))


def _local(href, parent):
    url = canonical_url(href, parent)
    if urlsplit(url).netloc != urlsplit(parent).netloc:
        raise ValueError('weekly_journal_link_leaves_issuer')
    return url


def _index(listing, issuer):
    reader = read_archive_html(listing)
    headings = [_text(n) for n in reader.nodes if n['tag'] == 'h1']
    titles = [_text(n) for n in reader.nodes if n['tag'] == 'title'
              and [p['tag'] for p in n['parents']] in (['head'], ['html', 'head'])]
    if (headings != ['navegando: semanario digital'] or len(titles) != 1
            or not titles[0].startswith('arquivo de semanario digital') or not issuer_in_title(issuer, titles[0])):
        raise ValueError('weekly_journal_owner_or_archive_heading_unverified')
    return reader


def journal(listing, scope, issuer, portal):
    """Bind a digital weekly archive to its verified municipal owner and named category."""
    if urlsplit(listing.url).netloc != urlsplit(portal).netloc:
        raise ValueError('weekly_journal_archive_leaves_issuer')
    _index(listing, issuer)
    return {'title': 'semanario digital', 'archive': listing.url, 'scope': scope, 'issuer_portal': portal,
            'format': FORMAT}


def _cards(reader, page):
    rows = []
    articles = [n for n in reader.nodes if n['tag'] == 'article']
    if not 1 <= len(articles) <= 32:
        raise ValueError('weekly_journal_listing_order_or_size_unverified')
    for article in articles:
        children = [n for n in reader.nodes if any(p is article for p in n['parents'])]
        labels = [n for n in children if n['tag'] == 'a' and any(p['tag'] == 'h2' for p in n['parents'])]
        clocks = [n for n in children if n['tag'] == 'time']
        if len(labels) != 1 or len(clocks) != 1 or not (match := _NUMBER.fullmatch(_text(labels[0]))):
            raise ValueError('weekly_journal_article_or_issue_number_unverified')
        stamp = datetime.fromisoformat(clocks[0]['attrs'].get('datetime', ''))
        if not stamp.tzinfo or dates(_text(clocks[0])) != {stamp.date().isoformat()}:
            raise ValueError('weekly_journal_article_date_mismatch')
        rows.append((stamp.date(), match[1], _local(labels[0]['attrs'].get('href'), page)))
    if [d for d, _, _ in rows] != sorted((d for d, _, _ in rows), reverse=True):
        raise ValueError('weekly_journal_listing_order_or_size_unverified')
    return rows


def editions(listing, day, issuer, fetch):
    """Walk only witnessed consecutive archive pages until every row for the day is bounded."""
    page, matches, previous = listing, [], date.max
    for ordinal in range(1, 9):
        reader = _index(page, issuer)
        rows = _cards(reader, page.url)
        if rows[0][0] > previous:
            raise ValueError('weekly_journal_pagination_order_changed')
        matches.extend((number, url, page.url) for when, number, url in rows if when == day)
        previous = rows[-1][0]
        next_links = {_local(n['attrs']['href'], page.url) for n in reader.nodes if n['tag'] == 'link'
                      and 'next' in n['attrs'].get('rel', '').split() and 'href' in n['attrs']}
        if previous < day:
            if len({i for i, _, _ in matches}) != len(matches) or len(matches) > 12:
                raise ValueError('weekly_journal_duplicate_or_excess_issues')
            return matches
        if not next_links:
            raise ValueError('weekly_journal_listing_day_boundary_unverified')
        expected = listing.url.rstrip('/') + f'/page/{ordinal + 1}/'
        if next_links != {expected} or not any(_local(a['attrs']['href'], page.url) == expected
                for a in reader.links if a['attrs'].get('href') == expected):
            raise ValueError('weekly_journal_next_page_unverified')
        page = fetch(expected, parent=page.url, timeout=20)
        if page.url != expected or page.status != 200:
            raise ValueError('weekly_journal_index_page_unavailable')
    raise ValueError('weekly_journal_pagination_budget')


def original(post, number, day):
    """Verify the edition's own post heading and date before selecting its single first-party PDF."""
    reader = read_archive_html(post)
    heading = [n for n in reader.nodes if n['tag'] == 'h1']
    if len(heading) != 1 or not (m := _NUMBER.fullmatch(_text(heading[0]))) or m[1] != number:
        raise ValueError('weekly_journal_post_number_mismatch')
    group = heading[0]['parents'][-1] if heading[0]['parents'] else None
    clocks = [n for n in reader.nodes if n['tag'] == 'time' and any(p is group for p in n['parents'])
              and any('date' in p['attrs'].get('class', '').split() for p in n['parents'])]
    if (len(clocks) != 1 or dates(_text(clocks[0])) != {day.isoformat()}
            or datetime.fromisoformat(clocks[0]['attrs'].get('datetime', '')).date() != day):
        raise ValueError('weekly_journal_post_date_mismatch')
    articles = [n for n in reader.nodes if n['tag'] == 'article'
                and 'category-semanario-digital' in n['attrs'].get('class', '').split()]
    links = {_local(n['attrs']['href'], post.url) for n in reader.links if len(articles) == 1
             and any(p is articles[0] for p in n['parents']) and urlsplit(n['attrs']['href']).path.lower().endswith('.pdf')}
    if len(links) != 1:
        raise ValueError('weekly_journal_unique_official_pdf_missing')
    return links.pop()


def verify_pdf(pages, witness, day, number):
    """Require the official electronic masthead, owner domain and matching printed date and issue."""
    lines = [normalized(line) for line in pages[0].splitlines()[:12] if line.strip()]
    host = urlsplit(witness['issuer_portal']).hostname.removeprefix('www.')
    issue = r'\bedicao\s*(?:n[º°o.]\s*)?' + re.escape(number) + r'(?!\w)'
    if ('semanario oficial eletronico' not in lines or host not in [s.removeprefix('www.') for s in lines]
            or not any(re.search(issue, line) and dates(line) == {day.isoformat()} for line in lines)):
        raise ValueError('weekly_journal_printed_owner_day_or_issue_mismatch')


def replay_parent(listing, edition, day, issuer, receipts, directory):
    """Reconstruct the same archive pages and post from retained HTTP parent edges."""
    from rebuild.listings.reader_capture import capture
    def captured(url, *, parent, timeout=None):
        parents, _, response = capture(receipts, url, directory)
        if parents != {parent}:
            raise ValueError('weekly_journal_capture_parent_mismatch')
        return response
    member = edition.get('number'), edition.get('post_url'), edition.get('index_url')
    if member not in editions(listing, day, issuer, captured):
        raise ValueError('weekly_journal_dated_post_missing_from_receipts')
    number, url, index = member
    post = captured(url, parent=index)
    if digest(post.raw) != edition.get('post_sha256') or original(post, number, day) != edition['edition_url']:
        raise ValueError('weekly_journal_original_or_post_receipt_mismatch')
    return url


def read_day(listing, witness, issuer, day, fetch, deadline, *, screen):
    """Retain scoped issue posts and verified original pages, exposing incomplete days explicitly."""
    from rebuild.listings.range_directory_edition import _screen
    result = {'editions': [], 'publications': [], 'gaps': []}
    members = editions(listing, day, issuer, fetch)
    if not members:
        result['gaps'].append({'url': listing.url, 'date': day.isoformat(), 'reason': 'date_absence_unproven'})
    listing_sha = retain(fetch.directory, listing.raw)
    for number, post_url, index_url in members:
        try:
            post = fetch(post_url, parent=index_url, timeout=20)
            if post.url != post_url or post.status != 200:
                raise ValueError('weekly_journal_post_unavailable')
            url = original(post, number, day)
            pdf = fetch(url, parent=post_url, limit=MAX_RESPONSE, timeout=25)
            if pdf.url != url or pdf.status != 200:
                raise ValueError('weekly_journal_pdf_unavailable')
            pages = _pdf_text(pdf.raw, deadline)
            verify_pdf(pages, witness, day, number)
        except (ValueError, OSError) as exc:
            result['gaps'].append({'url': post_url, 'date': day.isoformat(), 'reason': str(exc)[:200]})
            continue
        checksum = retain(fetch.directory, pdf.raw)
        text_sha = retain(fetch.directory, '\f'.join(pages).encode())
        result['editions'].append({'edition_url': url, 'edition_sha256': checksum, 'date': day.isoformat(),
                                   'listing_sha256': listing_sha, 'reader': 'dated_pdf_archive', 'pages': len(pages),
                                   'page_text_sha256': text_sha, 'number': number, 'index_url': index_url,
                                   'post_url': post_url, 'post_sha256': retain(fetch.directory, post.raw)})
        if screen:
            _screen(result, pages, url, day.isoformat(), fetch.directory, checksum, text_sha, deadline)
    return result


def qualify(listing, witness, issuer, today, bodies, deadline, fetch):
    """Qualify a recent publisher original and all additional editions advertised for the same day."""
    from rebuild.listings.range_municipal_referral import PROTOCOL
    from rebuild.listings.source_discovery_worker import _fetch
    from rebuild.listings.range_http import _one_request
    def read(url, **options):
        if fetch is _fetch and 'limit' in options:
            return _one_request(url, 'GET', None, {}, options['limit'], deadline, contexts={}, bounded_gzip=True)
        return fetch(url, deadline)
    read.directory = bodies
    days = {d for d, _, _ in _cards(_index(listing, issuer), listing.url) if today - timedelta(days=30) <= d <= today}
    reason = 'weekly_journal_no_recent_dated_post'
    for day in sorted(days, reverse=True)[:2]:
        result = read_day(listing, witness, issuer, day, read, deadline, screen=False)
        if result['gaps']:
            reason = result['gaps'][0]['reason']
            continue
        sample = result['editions'][0]
        ready = {'state': 'ready', 'protocol': PROTOCOL, 'scope': witness['scope'], 'edition_day': day.isoformat(),
                 'issuer': issuer, 'edition_journal': witness, 'listing_sha256': digest(listing.raw),
                 'originals': {e['edition_url']: e['edition_sha256'] for e in result['editions']}}
        return {'listing_sha256': ready['listing_sha256'], 'edition_day': day.isoformat(), 'daily_reader': ready,
                'post_url': sample['post_url'], 'post_sha256': sample['post_sha256'],
                'original_url': sample['edition_url'], 'original_sha256': sample['edition_sha256']}
    raise ValueError(reason)
