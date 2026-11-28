"""Schedule and read dated original editions nominated by the national directory."""
from datetime import date
import re
from urllib.parse import urlsplit

from rebuild.core.text import normalized
from rebuild.core.encoding import canonical, digest
from rebuild.inventory.authority_directories import directory_leads
from rebuild.listings.dated_edition_links import listing as _listing
from rebuild.listings.range_content import PUBLICATION, _pdf_text
from rebuild.transport.http import MAX_RESPONSE
from rebuild.transport.bodies import retain
from rebuild.listings.source_directory_edition import _masthead
from rebuild.listings import source_issue_calendar as calendar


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
        if 'dioe_client' in profile['edition_journal']:
            from rebuild.listings import dioe_archive
            return dioe_archive.read_day(listing, profile['edition_journal'], day, fetch, deadline, screen=True)
        if profile['edition_journal'].get('format') == 'wordpress_weekly_journal':
            from rebuild.listings import weekly_journal
            return weekly_journal.read_day(listing, profile['edition_journal'], profile['edition_issuer'],
                                          day, fetch, deadline, screen=True)
    sha = retain(fetch.directory, listing.raw)
    script = calendar.advertised_script(listing.raw.decode('latin1'), root)
    members, calendar_proof = {}, {}
    if script:
        members, calendar_proof = calendar.listed(script, root, day,
            lambda url, parent: fetch(url, parent=parent, timeout=20), fetch.directory)
        groups, more = [[u] for u in members], False
    else:
        groups, more = _listing(listing, day.isoformat())
    result = {'editions': [], 'publications': [], 'gaps': []}
    if script and not groups:
        # listed() permits zero members only on a dated, explicit publisher declaration.
        result['archive_coverage'] = [{'kind': 'issue_calendar', 'status': 'verified_no_edition',
            'date': day.isoformat(), 'url': calendar_proof['calendar_index_url'],
            'sha256': calendar_proof['calendar_index_sha256'], 'listing_sha256': sha,
            'script_url': script, 'script_sha256': calendar_proof['calendar_script_sha256']}]
    if (not groups and not script) or more or len(groups) > 12:
        why = 'date_absence_unproven' if not groups else 'edition_listing_incomplete'
        result['gaps'].append({'url': root, 'date': day.isoformat(), 'reason': why})
    seen = set()
    for urls in groups[:12]:
        try:
            url, raw, pages = _verified_pdf(urls, calendar_proof.get('calendar_index_url',root), day,
                                            profile, fetch, deadline)
            if script:
                calendar.verify_original(pages, members[url])
        except ValueError as exc:
            result['gaps'].append({'url': urls[0], 'date': day.isoformat(), 'reason': str(exc)})
            continue
        checksum = retain(fetch.directory, raw)
        if checksum in seen:
            if script:
                result['gaps'].append({'url': url, 'date': day.isoformat(),
                                       'reason': 'issue_calendar_duplicate_original_for_distinct_ids'})
            continue
        seen.add(checksum)
        text_hash = retain(fetch.directory, '\f'.join(pages).encode())
        result['editions'].append({**calendar_proof, 'edition_url': url, 'date': day.isoformat(), 'edition_sha256': checksum,
                                   'listing_sha256': sha, 'page_text_sha256': text_hash, 'pages': len(pages),
                                   'reader': 'dated_pdf_archive'})
        _screen(result, pages, url, day.isoformat(), fetch.directory, checksum, text_hash, deadline)
    return result


def _screen(result, pages, url, day, directory, checksum, text_hash, deadline):
    from rebuild.listings.edition_scan_screening import screen
    diagnostics = {}
    screened = screen(directory, checksum, pages, deadline, diagnostics=diagnostics)
    if diagnostics:
        result['editions'][-1]['screening_warnings'] = diagnostics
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
