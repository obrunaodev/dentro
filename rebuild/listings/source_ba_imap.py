"""Qualify a Bahia IMAP tenant through a verified issuer's literal diary link."""

from datetime import timedelta
import re
from time import monotonic
from urllib.parse import urlsplit

from rebuild.core.urls import canonical_url
from rebuild.core.encoding import digest
from rebuild.listings import ba_imap_protocol as imap, range_ba_imap as reader
from rebuild.transport.http import MIB
from rebuild.listings.range_http import OfficialFetch


GOVERNMENT_DOMAINS = ('.ba.gov.br', '.ba.leg.br')
_CAPTION = re.compile(r'(?:acess[eo] (?:o |ao )?)?(?:diario oficial|diario legislativo|imprensa oficial)(?:\s+.{1,50})?')


def diary_links(portal, raw):
    """Take only publisher URLs explicitly linked by the verified institution."""
    from rebuild.listings.source_discovery_worker import DirectoryLinks

    targets = set()
    for label, href in DirectoryLinks(raw.decode('utf-8', 'replace')).links:
        if not _CAPTION.fullmatch(label):
            continue
        try:
            url = canonical_url(href, portal)
            imap.tenant(url)
        except ValueError:
            continue
        if url != portal:
            targets.add(url)
    return sorted(targets)


def _capture(root, portal, scope, end, days, bodies, deadline, max_editions):
    profile = reader.profile_for(scope, root)
    fetch = OfficialFetch(root, profile, bodies, deadline)
    client, hashes = reader.read_tenant(root, fetch, profile)
    failure = 'imap_no_complete_dated_original'
    for offset in range(days):
        day = end - timedelta(days=offset)
        if monotonic() >= deadline:
            break
        try:
            result = reader.read_day(root, day, client, fetch, profile, deadline, max_editions=max_editions)
        except (OSError, ValueError) as error:
            failure = str(error)
            continue
        if result['gaps']:
            failure = result['gaps'][0]['reason']
            continue
        if not result['editions']:
            continue
        sample = result['editions'][0]
        return {'root': root, 'scope': scope, 'authority': profile['edition_issuer'], 'client': client,
                'verification': reader.QUALIFICATION, **hashes, 'issuer_portal': portal['root'],
                'issuer_portal_sha256': portal['root_sha256'], 'edition_day': day.isoformat(),
                'listing_sha256': sample['listing_sha256'], 'original_url': sample['edition_url'],
                'original_sha256': sample['edition_sha256'], 'original_number': sample['number'],
                'edition_count': len(result['editions']), 'candidate_pages': len(result['publications'])}
    raise ValueError(failure)


def qualify(scope, portal, end, bodies, deadline, *, bulk_days=None):
    """Verify an exact municipality and power from a recent complete diary date."""
    if (not isinstance(portal, dict) or portal.get('scope') != scope or not isinstance(portal.get('root'), str)
            or (host := urlsplit(portal['root']).hostname) is None or not host.endswith(GOVERNMENT_DOMAINS)):
        return [], ['imap_issuer_portal_outside_bahia_scope']
    checksum = portal.get('root_sha256')
    if not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum):
        raise ValueError('imap_issuer_portal_digest_invalid')
    file = bodies / checksum
    if not 0 < file.stat().st_size <= 3 * MIB or digest(raw := file.read_bytes()) != checksum:
        raise ValueError('imap_issuer_portal_bytes_unverified')
    if bulk_days is None:
        deadline = min(deadline, monotonic() + 18)
        days, roots, max_editions = 4, 2, 12
    elif type(bulk_days) is int and 1 <= bulk_days <= 14:
        days, roots, max_editions = bulk_days, 4, 80
    else:
        raise ValueError('imap_invalid_discovery_day_limit')
    issues = []
    for root in diary_links(portal['root'], raw)[:roots]:
        if monotonic() >= deadline:
            break
        try:
            proof = _capture(root, portal, scope, end, days, bodies, deadline, max_editions)
        except (OSError, ValueError) as error:
            issues.append(str(error)[:120])
        else:
            return [('diario', root, [scope], proof)], issues
    return [], issues or ['imap_verified_referral_missing']
