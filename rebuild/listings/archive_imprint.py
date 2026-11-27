"""Recover a delegated municipal journal from a government-hosted edition's own imprint."""
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import retain

_VIEWER = re.compile(rb"""\bdefaultUrl\s*:\s*\{\s*value\s*:\s*["']([^"'<>\s]{1,500}\.pdf)["']""")


def _site(url):
    return urlsplit(url).hostname.removeprefix('www.')


def _same_site(href, parent):
    url = canonical_url(href, parent)
    if _site(url) != _site(parent):
        raise ValueError('archive_imprint_leaves_issuer')
    return url


def _read(url, fetch, deadline, bodies, chain):
    for _ in range(3):
        response = fetch(url, deadline)
        if response.url != url:
            raise ValueError('archive_imprint_unwitnessed_redirect')
        chain.append({'url': url, 'sha256': retain(bodies, response.raw), 'status': response.status})
        if response.status == 200:
            return response
        if response.status not in (301, 302, 303, 307, 308) or not response.headers.get('location'):
            break
        url = _same_site(response.headers['location'], url)
    raise ValueError('archive_imprint_official_page_unavailable')


def _latest_viewer(archive):
    from rebuild.listings.source_discovery_worker import DirectoryLinks
    links = DirectoryLinks(archive.raw.decode('utf-8', 'replace')).links
    for caption, href in links:
        if caption in ('ler online', 'visualizar edicao', 'ver edicao'):
            return _same_site(href, archive.url)
    raise ValueError('archive_imprint_dated_viewer_missing')


def printed_delegation(page, issuer, portal, suggested):
    """Require a dated municipal masthead and the issuer's own Site/Diário entries."""
    from rebuild.listings.dioe_archive import TENANT
    lines = [normalized(line) for line in page.splitlines() if line.strip()]
    city = normalized(issuer).removeprefix('prefeitura municipal de ')
    banner = lines[:12]
    if not ('diario oficial' in banner and 'municipio de ' + city in banner and
            any('edicao' in line and len(dates(line)) == 1 for line in banner)):
        raise ValueError('archive_imprint_owner_or_edition_unverified')
    if lines.count(normalized(issuer)) != 1:
        raise ValueError('archive_imprint_issuer_block_missing')
    block = []
    for line in lines[lines.index(normalized(issuer)) + 1:][:12]:
        if re.match(r'(?:camara|prefeitura|instituto|autarquia|secretaria)\b', line):
            break
        block.append(line)
    sites = [line[6:].strip().removeprefix('https://').removeprefix('www.').rstrip('/')
             for line in block if line.startswith('site: ')]
    referrals = [line[7:].strip().removeprefix('https://').removeprefix('www.').rstrip('/')
                 for line in block if line.startswith('diario: ')]
    if sites != [_site(portal)] or len(referrals) != 1:
        raise ValueError('archive_imprint_issuer_contact_unverified')
    matches = {url for url in suggested if TENANT.fullmatch(url) and
               url.removeprefix('https://').removeprefix('www.').rstrip('/') == referrals[0]}
    if len(matches) != 1:
        raise ValueError('archive_imprint_does_not_name_exact_journal')
    return matches.pop()


def resolve(archive_url, portal, issuer, suggested, bodies, deadline, fetch):
    """Follow a first-party issue viewer and return the witnessed journal and retained chain."""
    chain = []
    archive = _read(_same_site(archive_url, portal), fetch, deadline, bodies, chain)
    viewer = _read(_latest_viewer(archive), fetch, deadline, bodies, chain)
    paths = set(_VIEWER.findall(viewer.raw))
    if len(paths) != 1:
        raise ValueError('archive_imprint_unique_original_missing')
    original = _read(_same_site(paths.pop().decode('ascii'), viewer.url), fetch, deadline, bodies, chain)
    page, = _pdf_text(original.raw, deadline, page=1)
    return printed_delegation(page, issuer, portal, suggested), chain
