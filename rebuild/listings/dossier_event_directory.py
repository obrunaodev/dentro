"""Follow configured institutional directories through the exact gazette backlink."""

from datetime import date
import re
from urllib.parse import urlencode, urlsplit

from rebuild.blind.handoff import _StaticHandoffHTML
from rebuild.core.text import normalized
from rebuild.core.urls import canonical_url
from rebuild.core.encoding import digest
from rebuild.listings import dossier_unimontes as unimontes, range_pbh_recruitment as pbh
from rebuild.listings.range_active_index import _notice_identity
from rebuild.listings.range_archive import _nav_target
from rebuild.transport.http import Response, SourceFailure
from rebuild.transport.bodies import retain


SELF_RUN = ('unimontes', 'ifmg')


def _links(response):
    media = response.headers.get('content-type', '').partition(';')[0].lower()
    if media != 'text/html':
        raise SourceFailure('institution_directory_media_unverified')
    reader = _StaticHandoffHTML(response.raw.decode('utf-8'))
    for link in reader.links:
        parents = link['parents']
        if not parents or any(parent['tag'] in ('nav', 'header', 'footer') or 'hidden' in parent['attrs']
                              for parent in [*parents, link]):
            continue
        component = next((parent for parent in reversed(parents) if parent['tag'] in ('li', 'tr', 'p')), None)
        if component is None:
            continue
        literal = link['attrs']['href']
        try:
            yield component, literal, canonical_url(literal, response.url)
        except ValueError:
            continue


def _read(fetch, url, parent):
    fetch.grant(url)
    response = fetch(url, parent=parent)
    if response.url != url:
        raise SourceFailure('institution_directory_redirect_unqualified')
    return response


def _browser(fetch, response, exact):
    from backend.collectors.browser_client import render_application_shell

    if not exact or any(urlsplit(url).hostname != urlsplit(response.url).hostname for url in exact):
        raise SourceFailure('institution_browser_scope_unqualified')
    grants = {'roots': [], 'exact': sorted({response.url, *exact})}
    body = render_application_shell(response.url, response.raw, 3 * 1024 * 1024, grants)
    evidence = getattr(body, 'browser_evidence', None)
    if evidence is None:
        raise SourceFailure('institution_listing_browser_pending')
    raw = bytes(body)
    checksum = retain(fetch.directory, raw)
    if evidence['sha256'] != checksum:
        raise SourceFailure('institution_browser_digest_mismatch')
    fetch.receipts.append({'url': response.url, 'parent_sha256': digest(response.raw),
                           'sha256': checksum, 'bytes': len(raw), 'browser': evidence})
    return Response(response.url, raw, response.status, response.headers)


def _pbh(fetch, expected, root, scope, parent):
    home = _read(fetch, root, parent)
    archive = _read(fetch, _nav_target(home, pbh.ARCHIVE), home.url)
    published = date.fromisoformat(expected.day)
    parameters = {pbh.MODE: pbh.MODALITIES[0], pbh.MIN_DATE: expected.day, pbh.MAX_DATE: expected.day}
    index = archive.url + '?' + urlencode(parameters)
    fetch.grant(index)
    response, rows = pbh._query(fetch, pbh.MODALITIES[0], (published, published))
    matches = [url for url, (_, title) in rows.items() if url.startswith(scope)
               and _notice_identity(title) == f'{expected.number}/{expected.year}']
    if len(matches) != 1:
        raise SourceFailure('institution_opening_missing_or_ambiguous')
    return _read(fetch, matches[0], response.url)


def _institution_edges(fetch, expected, entry, links, parent):
    from rebuild.listings.dossier_event_discovery import _in_scope, _link, organizer_route

    root, scope = entry['root'], entry['scope']
    preferred = {edge['url'] for edge in links if _in_scope(edge['url'], scope) and not urlsplit(edge['url']).query
                 and not urlsplit(edge['url']).path.endswith(('.pdf', '.docx', '.zip'))}
    if len(preferred) > 3:
        raise SourceFailure('institution_referral_scope_ambiguous')
    if preferred:
        pages = [_read(fetch, url, parent) for url in sorted(preferred)]
    elif entry.get('reader') == 'pbh':
        pages = [_pbh(fetch, expected, root, scope, parent)]
    else:
        pages = [_read(fetch, root, parent)]
    for page in pages:
        rows = list(_links(page))
        if not rows and 'browser_exact' in entry:
            page = _browser(fetch, page, set(entry['browser_exact']))
            rows = list(_links(page))
        anchored = {id(component) for component, _, url in rows if url == expected.gazette}
        sha256 = digest(page.raw)
        for component, literal, url in rows:
            if id(component) not in anchored or not organizer_route(url):
                continue
            context = ' '.join(' '.join(component['text']).split())
            if len(context) <= 4000 and re.search(r'\b(?:banca|cebraspe|ibgp|instituto brasileiro de gestao)\b',
                                                   normalized(context)):
                yield _link(url, page.url, literal, 'institution_href', sha256,
                            context=context, gazette_backlink=expected.gazette)


def self_run_event(fetch, source, expected, entries):
    """Return the event a reviewed self-run portal lists for the opening, or None without such a portal."""
    portals = [entry for entry in entries if entry.get('reader') in SELF_RUN]
    if not portals:
        return None
    if len(portals) > 1:
        raise SourceFailure('institution_directory_scope_ambiguous')
    if portals[0]['reader'] != 'unimontes':
        raise SourceFailure('institution_reader_pending')
    return unimontes.event(fetch, source, expected, portals[0])


def directory_referrals(fetch, source, expected, entries, links):
    """Return organizer referrals only from a configured page that cites the exact opening."""
    if len(entries) > 3:
        raise SourceFailure('institution_directory_scope_ambiguous')
    return [edge for entry in entries for edge in _institution_edges(fetch, expected, entry, links, source['url'])]
