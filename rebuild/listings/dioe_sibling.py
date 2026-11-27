"""Verify a city-wide municipal journal named by the same municipality's other power."""

import re
from time import monotonic
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings import dioe_archive
from rebuild.listings.national_source_leads import institution_candidates, municipal_identity, municipal_peer


def colophon(cover, witness, issuer):
    """Require the city hall's publisher block and its exact journal address on the original cover."""
    # In the two-column colophon the left column is the table of contents and can name another issuer.
    lines = [normalized(re.split(r' {4,}', line.strip())[-1]) for line in cover.splitlines() if line.strip()]
    if not {'expediente', 'entidades'} <= set(lines):
        return False
    sites = {urlsplit(row['url']).hostname.removeprefix('www.') for row in institution_candidates(witness['scope'])}
    tenant = dioe_archive.TENANT.fullmatch(witness['archive'])[1]
    journal = r'diario:\s*(?:www\.)?imprensaoficialmunicipal\.com\.br/' + re.escape(tenant) + '/?'
    for i, line in enumerate(lines):
        if line != issuer or 'entidades' not in lines[:i]:
            continue
        block = []
        for entry in lines[i+1:i+11]:
            if entry.startswith(('prefeitura ', 'camara ', 'instituto ', 'autarquia ')):
                break
            block.append(entry)
        if (any(re.fullmatch(r'cnpj\s*:?\s*\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}', s) for s in block)
                and any(s.removeprefix('site: ').removeprefix('www.') in sites for s in block if s.startswith('site: '))
                and any(re.fullmatch(journal, s) for s in block)):
            return True
    return False


def _journal_from_peer(scope, proof, end, bodies, deadline, fetch, only_target):
    from rebuild.listings.municipal_archive_referrals import same_archive
    from rebuild.listings.source_discovery_worker import DirectoryLinks
    links = DirectoryLinks((bodies / proof['root_sha256']).read_bytes().decode(proof['root_charset'])).links
    urls = set()
    for label, href in links:
        if label != 'diario oficial do municipio':
            continue
        try:
            url = canonical_url(href, proof['root'])
        except ValueError:
            continue
        if dioe_archive.TENANT.fullmatch(url) and (only_target is None or same_archive(only_target,url)):
            urls.add(url)
    if len(urls) != 1:
        raise ValueError('dioe_sibling_municipal_journal_referral_missing')
    root, = urls
    listing = fetch(root,deadline)
    if listing.url != root:
        raise ValueError('dioe_sibling_journal_redirected')
    issuer = normalized(municipal_identity(scope))
    city = issuer.removeprefix('prefeitura municipal de ')
    journal = dioe_archive.journal(listing,scope,city,proof['root'])
    evidence = dioe_archive.qualify(listing,journal,issuer,end,bodies,deadline,fetch)
    return ('diario',root,[scope],dict(evidence, root=root, root_sha256=evidence['listing_sha256'],
            authority=issuer, issuer_portal=proof['root'], issuer_portal_sha256=proof['root_sha256'],
            referral='sibling_municipal_journal', verification='issuer_portal_and_dated_edition'))


def qualify(scope, end, bodies, deadline, fetch, inventory, *, only_target=None):
    """Use a verified Câmara's city-wide journal link with printed Prefeitura publisher evidence."""
    from rebuild.listings.source_discovery_worker import _verified_portal
    if not scope.startswith('municipal:executive:35:'):
        return [], []
    peer = municipal_peer(scope)
    issues = []
    candidates = institution_candidates(peer, inventory)
    for row in sorted(candidates, key=lambda row: urlsplit(row['url']).hostname.startswith('sapl.')):
        if monotonic() >= deadline:
            break
        if not urlsplit(row['url']).hostname.endswith('.sp.leg.br'):
            continue
        try:
            portal = _verified_portal(row,bodies,deadline,fetch)
            route = _journal_from_peer(scope,portal,end,bodies,deadline,fetch,only_target)
        except (OSError, ValueError) as error:
            issues.append(str(error)[:200])
            continue
        return [('orgao',portal['root'],[peer],portal),route], issues
    return [], issues or ['dioe_sibling_journal_unverified']
