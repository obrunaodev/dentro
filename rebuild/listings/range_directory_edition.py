"""Schedule and read dated original editions nominated by the national directory."""
from datetime import date
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import canonical, digest
from rebuild.inventory.authority_directories import directory_leads
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_content import PUBLICATION, _pdf_text
from rebuild.listings.range_http import MAX_RESPONSE, retain
from rebuild.listings.source_directory_edition import _masthead


QUALIFICATION = 'official_directory_and_dated_original'


def dedicated_bindings(connection):
    """Identify the scope and URL pairs already owned by reviewed static schedules."""
    from rebuild.listings.date_range import _bounded_json
    from rebuild.listings.pilot_schedule import ROOTS
    from rebuild.listings.source_url_registry import scopes_for

    policy = _bounded_json(ROOTS)
    roots = {r['id']: r for r in policy['roots'] if r['kind'] == 'publication_directory'}
    pairs = set()
    for root_id, url in connection.execute("""SELECT target#>>'{root,id}',target->>'url'
        FROM dentro_iaia_source_recheck_schedule WHERE kind='range' AND target#>>'{root,id}'=ANY(%s)""",
                                            (list(roots),)):
        if url == roots[root_id]['url']:
            pairs.update(s + '|' + url for s in scopes_for(roots[root_id], policy))
    return list(pairs)


def enroll(connection, scope, first_day, lookback, *, only_url=None, window=None):
    """Enroll exact independently verified editions once; retain prior schedule ownership."""
    from rebuild.listings import daily_store
    from rebuild.listings.source_url_registry import current

    if not scope.startswith(('state:', 'federal:')) or not 1 <= lookback <= 31:
        raise ValueError('Expected a nonmunicipal scope and 1–31 day lookback')
    leads = directory_leads(scope, 'diario')
    protected = set(dedicated_bindings(connection))
    keys = []
    for kind, url, proof in current(connection, scope):
        if (kind != 'diario' or proof.get('verification') != QUALIFICATION or only_url not in (None, url)
                or scope + '|' + url in protected):
            continue
        seed = next((r for r in leads if r['url'] in (proof.get('url'), url)
                     and r['directory_sha256'] == proof.get('directory_sha256')), None)
        if (seed is None or proof.get('scope') != scope or proof.get('root') != url
                or seed['edition_issuer'] != proof.get('edition_issuer')
                or not 0 <= (first_day - date.fromisoformat(proof['edition_day'])).days <= 30
                or not all(re.fullmatch(r'[a-f0-9]{64}', proof.get(k, '')) for k in ('listing_sha256', 'original_sha256'))):
            raise ValueError('Dated original no longer qualifies for this scope')
        identity = 'official-edition-' + digest(canonical([scope, url]))[:40]
        profile = {'adapter': 'portal', 'protocol': 'scoped-edition-daily', 'hosts': [urlsplit(url).hostname],
                   'edition_scope': scope, 'edition_issuer': seed['edition_issuer']}
        target = {'root': {'id': identity, 'kind': 'publication_directory', 'scope': scope, 'branch': scope.split(':')[1]},
                  'url': url, 'lookback': lookback, 'profile': profile}
        keys.append(daily_store.enroll(connection, 'range', identity, target, first_day, window=window, proof=proof))
    return keys


def _listing(response, day):
    reader = read_archive_html(response)
    groups, files, stamps = {}, {}, set()
    next_page = False
    unverified = False
    for a in reader.nodes:
        if a['tag'] != 'a':
            continue
        label = normalized(' '.join(a['text']))
        next_page |= 'next' in a['attrs'].get('rel', '').split() or label in ('proxima', 'proxima pagina')
        if len(label) > 160 or not label:
            continue
        row = next((p for p in reversed(a['parents']) if p['tag'] in ('tr', 'li', 'article')), a)
        labelled = bool(re.search(r'\b(?:diario|edicao)\b', label))
        ds = set()
        try:
            ds = dates(re.sub(r'\b(\d{2})-(\d{2})-(\d{4})\b', r'\1/\2/\3', label)) if labelled else set()
            if len(ds) == 1:
                stamps.update(ds)
            url = canonical_url(a['attrs'].get('href'), response.url)
            if urlsplit(url).hostname != urlsplit(response.url).hostname or url == response.url:
                unverified |= day in ds
                continue
            if labelled and ds == {day}:
                groups.setdefault(id(row), set()).add(url)
            elif label in ('download (pdf)', 'baixar pdf', 'baixar (pdf)') and '.pdf' in url.lower() and dates(url) == {day}:
                files.setdefault(id(row), set()).add(url)
        except ValueError:
            unverified |= labelled and day in ds
            continue
    # Only a unique download alongside one dated title can represent the same edition.
    options = [(sorted(files[k]) + sorted(urls)) if len(files.get(k, ())) == len(urls) == 1 else [u]
               for k, urls in groups.items() for u in sorted(urls)]
    return options, unverified or next_page and not any(s < day for s in stamps)


def _verified_pdf(urls, root, expected, profile, fetch, deadline):
    for url in urls:
        try:
            original = fetch(url, parent=root, limit=MAX_RESPONSE, timeout=20)
            if original.url != url or original.status != 200:
                continue
            pages = _pdf_text(original.raw, deadline)
            issuer = {'scope': profile['edition_scope'], 'edition_issuer': profile['edition_issuer']}
            check = _masthead
            if issuer['scope'].startswith('municipal:'):
                from rebuild.listings.range_municipal_referral import masthead as check
                if profile.get('edition_journal'):
                    issuer['edition_journal'] = profile['edition_journal']
            if check(pages, issuer, expected) == expected.isoformat():
                return url, original.raw, pages
        except (ValueError, OSError):
            continue
    raise ValueError('advertised_edition_original_or_masthead_unverified')


def scan(root, day, fetch, profile, deadline):
    """Retain all listed originals and per-page leads; unseen dates and missing pages are explicit gaps."""
    listing = fetch(root, timeout=20)
    if listing.url != root or listing.status != 200:
        raise ValueError('unavailable_scoped_gazette_archive')
    if profile.get('edition_journal'):
        from rebuild.listings.range_municipal_referral import attest_listing
        attest_listing(listing, profile)
    sha = retain(fetch.directory, listing.raw)
    groups, more = _listing(listing, day.isoformat())
    result = {'editions': [], 'publications': [], 'gaps': []}
    if not groups or more or len(groups) > 12:
        why = 'date_absence_unproven' if not groups else 'edition_listing_incomplete'
        result['gaps'].append({'url': root, 'date': day.isoformat(), 'reason': why})
    seen = set()
    for urls in groups[:12]:
        try:
            url, raw, pages = _verified_pdf(urls, root, day, profile, fetch, deadline)
        except ValueError as exc:
            result['gaps'].append({'url': urls[0], 'date': day.isoformat(), 'reason': str(exc)})
            continue
        checksum = retain(fetch.directory, raw)
        if checksum in seen:
            continue
        seen.add(checksum)
        text_hash = retain(fetch.directory, '\f'.join(pages).encode())
        result['editions'].append({'edition_url': url, 'date': day.isoformat(), 'edition_sha256': checksum,
                                   'listing_sha256': sha, 'page_text_sha256': text_hash, 'pages': len(pages),
                                   'reader': 'dated_pdf_archive'})
        _screen(result, pages, url, day.isoformat(), fetch.directory, checksum, text_hash, deadline)
    return result


def _screen(result, pages, url, day, directory, checksum, text_hash, deadline):
    from rebuild.listings.edition_scan_screening import screen
    screened = screen(directory, checksum, pages, deadline)
    for n, page in enumerate(pages, 1):
        row = {'url': url, 'date': day, 'page': n}
        observed = screened.get(n, {})
        recovered = observed.get('text', '')
        issue = observed.get('reason')
        if issue or not (page.strip() or recovered):
            result['gaps'].append({**row, 'reason': issue or 'native_pdf_text_missing'})
        if any(PUBLICATION.search(normalized(value[i:i+32064])) for value in (page, recovered)
               for i in range(0, len(value), 32000)):
            lead = {**row, 'kind': 'page_lead', 'pdf_sha256': checksum, 'page_text_sha256': text_hash}
            if recovered:
                lead['screening_text_sha256'] = observed['screening_text_sha256']
            result['publications'].append(lead)
    receipts = {str(n): r['screening_text_sha256'] for n, r in screened.items() if 'screening_text_sha256' in r}
    if receipts:
        result['editions'][-1]['screened_pages'] = receipts
