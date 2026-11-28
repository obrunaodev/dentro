"""Qualify Bahia IMAP diaries from official issuer portals and a bounded date window."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from functools import partial
import json
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from rebuild.listings import ba_imap_protocol as imap, range_ba_imap as reader, source_ba_imap
from rebuild.listings.national_registry_batch import scopes
from rebuild.listings.national_source_leads import institution_candidates, municipal_identity
from rebuild.listings.source_discovery_worker import _fetch, _verified_portal


def qualify(scope, start, days, directory):
    """Find one reproducible tenant, keeping failed candidates as gaps for the exact scope."""
    deadline = monotonic() + 90
    issues, checked = set(), set()
    authority = municipal_identity(scope)
    for candidate in institution_candidates(scope):
        if not urlsplit(candidate['url']).hostname.endswith(source_ba_imap.GOVERNMENT_DOMAINS):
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
        try:
            routes, rejected = source_ba_imap.qualify(scope, portal, start, directory, deadline, bulk_days=days)
        except (OSError, ValueError) as error:
            issues.add(str(error)[:120])
            continue
        if routes:
            return {'scope': scope, 'issuer': portal, 'proof': routes[0][3], 'issues': sorted(issues | set(rejected))}
        issues.update(rejected)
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
    from rebuild.institutions.sync import connect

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
