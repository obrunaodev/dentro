"""Qualify Bahia IMAP diaries from official issuer portals and a bounded date window."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from functools import partial
import json
from pathlib import Path
import re
from time import monotonic
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings import ba_imap_protocol as imap, range_ba_imap as reader
from rebuild.listings.national_registry_batch import scopes
from rebuild.listings.national_source_leads import institution_candidates, municipal_identity
from rebuild.listings.range_http import OfficialFetch
from rebuild.listings.source_discovery_worker import DirectoryLinks, _fetch, _verified_portal


_GOV = ('.ba.gov.br', '.ba.leg.br')
_CAPTION = re.compile(r'(?:acess[eo] (?:o |ao )?)?(?:diario oficial|diario legislativo|imprensa oficial)(?:\s+.{1,50})?')


def diary_links(portal, raw):
    """Take only publisher URLs explicitly linked by the verified institution."""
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
    return sorted(targets)[:4]


def _capture(root, portal, scope, start, days, directory, deadline):
    profile = reader.profile_for(scope, root)
    fetch = OfficialFetch(root, profile, directory, deadline)
    client, hashes = reader.read_tenant(root, fetch, profile)
    failure = 'imap_no_complete_dated_original'
    for offset in range(days):
        day = start - timedelta(days=offset)
        try:
            result = reader.read_day(root, day, client, fetch, profile, deadline)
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
                'original_sha256': sample['edition_sha256'], 'edition_count': len(result['editions']),
                'candidate_pages': len(result['publications'])}
    raise ValueError(failure)


def qualify(scope, start, days, directory):
    """Find one reproducible tenant, keeping failed candidates as gaps for the exact scope."""
    deadline = monotonic() + 90
    issues, checked = set(), set()
    authority = municipal_identity(scope)
    for candidate in institution_candidates(scope):
        if not urlsplit(candidate['url']).hostname.endswith(_GOV):
            continue
        lead = {'seed_basis': 'national_directory'} | candidate | {'authority': authority}
        try:
            portal = _verified_portal(lead, directory, min(deadline, monotonic() + 5), _fetch)
        except (OSError, ValueError) as error:
            issues.add(str(error)[:120])
            continue
        if portal['root'] in checked:
            continue
        checked.add(portal['root'])
        raw = (directory / portal['root_sha256']).read_bytes()
        for root in diary_links(portal['root'], raw):
            try:
                proof = _capture(root, portal, scope, start, days, directory, deadline)
            except (OSError, ValueError) as error:
                issues.add(str(error)[:120])
            else:
                return {'scope': scope, 'issuer': portal, 'proof': proof, 'issues': sorted(issues)}
    return {'scope': scope, 'issues': sorted(issues) or ['imap_verified_referral_missing']}


def record(connection, row, observed):
    """Write the coherent issuer and exact archive proof, keeping repeated originals idempotent."""
    from rebuild.listings.source_url_registry import _record

    scope, issuer, proof = (row[k] for k in ('scope', 'issuer', 'proof'))
    root = proof['root']
    profile = reader.profile_for(scope, root, proof['client'])
    if (not imap.valid_client(proof['client']) or scope != proof.get('scope') or scope != issuer.get('scope')
            or proof.get('verification') != reader.QUALIFICATION
            or issuer.get('authority') != profile['edition_issuer'] or proof.get('authority') != profile['edition_issuer']
            or proof.get('issuer_portal') != issuer.get('root') or proof.get('issuer_portal_sha256') != issuer.get('root_sha256')
            or not 0 <= (observed - date.fromisoformat(proof['edition_day'])).days <= 30):
        raise ValueError('BA IMAP observation scope or referral mismatch')
    with connection.transaction():
        connection.execute('SELECT pg_advisory_xact_lock(1313093)')
        existing = connection.execute("""SELECT 1 FROM public.dentro_iaia_official_source_history
            WHERE scope=%s AND kind='diario' AND url=%s AND evidence->>'verification'=%s
                AND evidence->>'original_sha256'=%s AND observed_on=%s LIMIT 1""",
            (scope, root, reader.QUALIFICATION, proof['original_sha256'], observed)).fetchone()
        if existing:
            return False
        _record(connection, [scope], 'orgao', 'ba-imap-referral:' + issuer['root'], observed, issuer['root'], issuer)
        _record(connection, [scope], 'diario', 'ba-imap-tenant:' + root, observed, root, proof)
    return True


def discover(args, connection, observed):
    """Write one evidence row per configured scope and optionally add the qualified observations."""
    selected = [scope for scope in scopes(uf='BA') if scope.startswith('municipal:') and scope > args.after]
    selected = selected[:args.limit]
    counts = Counter()
    work = partial(qualify, start=args.end, days=args.days, directory=args.evidence)
    with args.output.open('x', encoding='utf-8') as output, ThreadPoolExecutor(max_workers=args.workers) as pool:
        for row in pool.map(work, selected):
            counts['scopes'] += 1
            if 'proof' in row:
                proof = row['proof']
                counts[row['scope'].split(':')[1]] += 1
                counts['complete_editions'] += proof['edition_count']
                counts['candidate_pages'] += proof['candidate_pages']
                if connection is not None:
                    counts['registered'] += record(connection, row, observed)
            else:
                counts['unqualified'] += 1
            output.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + '\n')
            output.flush()
    return dict(counts)


def main():
    """Run a date-only discovery sweep from the national inventory with optional enrollment writes."""
    from rebuild.listings.runner import connect

    today = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--days', type=int, choices=range(1, 15), default=5, metavar='1..14')
    parser.add_argument('--workers', type=int, choices=range(1, 9), default=4, metavar='1..8')
    parser.add_argument('--after', default='')
    parser.add_argument('--limit', type=int, choices=range(1, 835), default=834, metavar='1..834')
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--register', action='store_true')
    args = parser.parse_args()
    if not 0 <= (today - args.end).days <= 31 - args.days:
        parser.error('The requested window must be within the last 30 Brasília calendar days')
    args.evidence.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.register:
        with connect() as connection:
            result = discover(args, connection, today)
    else:
        result = discover(args, None, today)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
