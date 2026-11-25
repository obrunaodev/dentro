"""Run dated archive discovery from the exact memberships in official roster checkpoints."""
import argparse
from datetime import date
from functools import partial
import json
from pathlib import Path
import re

from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.date_range import observe, roots_and_profiles, run, run_identity
from rebuild.listings.member_channels import PBH_SOURCE, institution_id, refresh_pbh_routes
from rebuild.listings.range_http import MIB, Response, issuer_contexts
from rebuild.listings.range_member_archive import host_aliases, permitted_host
from rebuild.listings.range_registry import verified_members
from rebuild.listings.range_store import previous
from rebuild.listings.runner import connect

TRANSIENT = frozenset({'transport_TimeoutError', 'response_deadline', 'scope_budget_exhausted',
                       'http_502', 'http_503', 'http_504'})


def _retained_roster(coverage, requests, rule, bodies):
    url, key = coverage['url'], coverage['sha256']
    matched = [row for row in requests if row['url'] == url and row['status'] == 200 and row.get('sha256') == key]
    if not matched or not re.fullmatch('[a-f0-9]{64}', key):
        raise ValueError('Directory roster has no successful official receipt')
    path = bodies / key
    if not path.is_file() or path.is_symlink() or not 0 < path.stat().st_size <= 3 * MIB:
        raise ValueError('Directory roster body missing or out of bounds')
    raw = path.read_bytes()
    if digest(raw) != key:
        raise ValueError('Directory roster body hash changed')
    encoding = rule.get('charset', 'utf-8')
    response = Response(url, raw, 200, {'content-type': 'text/html; charset=' + encoding})
    members = verified_members(response, rule)
    if members != coverage['members'] or coverage['scope'] != rule['scope']:
        raise ValueError('Directory member claims differ from the official response')
    return members


def _member_task(member, root, coverage, receipt, rule, channels):
    url = canonical_url(member['url'])
    member_id = institution_id(root['id'], member)
    representative = {**root, 'id': member_id, 'kind': 'institution_portal'}
    source = {'directory_root': root['id'], 'directory_url': coverage['url'], 'directory_sha256': coverage['sha256'],
              'directory_receipt': receipt, 'member_url': member['url'], 'member_name': member['name']}
    profile = {'adapter': 'portal', 'protocol': 'member-archive-discovery', 'hosts': sorted(host_aliases(url)),
               'member_source': source, 'member_discovery': rule}
    if member_id in channels:
        profile['shared_member_channel'] = channels[member_id]
    return representative, url, profile


def member_tasks(connection, roots, roster_run, window, bodies):
    """Bind the collected member plan to checked roster bodies and their PostgreSQL receipts."""
    tasks = []
    bounds = [value.isoformat() for value in window]
    for root, _, profile in roots:
        if 'member_discovery' not in profile or 'directory' not in profile:
            raise ValueError('Selected root has no member archive policy')
        saved = previous(connection, roster_run, root['id'], window[0])
        if saved is None:
            raise ValueError('Selected roster has no database checkpoint')
        attempt, _, receipt, result = saved
        if result['window'] != bounds or result['root'] != root:
            raise ValueError('Directory checkpoint scope differs')
        coverage = result.get('directory_coverage')
        if coverage is None and attempt == 2 and result['state'] == 'blocked':
            first = previous(connection, roster_run, root['id'], window[0], attempt=1)
            if first is not None:
                _, _, receipt, result = first
                coverage = result.get('directory_coverage')
        if coverage is None or result['window'] != bounds or result['root'] != root:
            raise ValueError('Directory checkpoint scope or membership evidence differs')
        members = _retained_roster(coverage, result['requests'], profile['directory'], bodies)
        routes = {}
        if any(reader.get('protocol') == PBH_SOURCE for reader in profile.get('supplements', ())):
            evidence = {'directory_url': coverage['url'], 'directory_sha256': coverage['sha256'],
                        'directory_receipt': receipt}
            observed = refresh_pbh_routes(connection, roster_run, root['id'], window[0], saved, evidence, members, bodies)
            routes = {route['institution_id']: route['selector'] for route in observed['routes']}
        tasks.extend(_member_task(member, root, coverage, receipt, profile['member_discovery'], routes)
                     for member in members)
    if not 1 <= len(tasks) <= 366 or len({root['id'] for root, _, _ in tasks}) != len(tasks):
        raise ValueError('Process a bounded unique directory group')
    return tasks


def transient_members(connection, tasks, window, observation):
    """Select first attempts with a transient source failure for one bounded retry."""
    identity = run_identity(tasks, window, observation)
    selected = set()
    for root, _, _ in tasks:
        saved = previous(connection, identity, root['id'], window[0])
        if (saved and saved[0] == 1 and saved[3]['state'] in ('blocked','partial')
                and any(gap['reason'] in TRANSIENT for gap in saved[3]['gaps'])):
            selected.add(root['id'])
    return selected


def _contexts(path, roots):
    if path is None:
        return {}
    if not 0 < path.stat().st_size <= 16384:
        raise ValueError('Bounded member issuer supplement required')
    names = json.loads(path.read_bytes())
    if not isinstance(names, dict):
        raise ValueError('Named member issuer supplements required')
    rules = [profile['member_discovery'] for _, _, profile in roots]
    approved = {host for host in names if any(permitted_host('https://' + host + '/', rule) for rule in rules)}
    return issuer_contexts(path, approved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--roots', type=Path, required=True)
    parser.add_argument('--profiles', type=Path, default=Path(__file__).with_name('range_sources.json'))
    parser.add_argument('--directory-root', action='append', required=True)
    parser.add_argument('--roster-run', required=True)
    parser.add_argument('--roster-work', type=Path, required=True)
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--observation', default='member-archive-discovery-v1')
    parser.add_argument('--retry-transient', action='store_true')
    parser.add_argument('--tls-issuers', type=Path)
    parser.add_argument('--seconds', type=int, default=600)
    parser.add_argument('--max-tasks', type=int, default=366)
    args = parser.parse_args()
    if (not re.fullmatch('[a-f0-9]{64}', args.roster_run) or not 1 <= args.seconds <= 1800
            or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}', args.observation)
            or not 1 <= args.max_tasks <= 366 or not 0 <= (args.end - args.start).days <= 365):
        parser.error('Valid roster run, date window and finite execution budgets required')
    roots = roots_and_profiles(args.roots, args.profiles, args.directory_root)
    contexts = _contexts(args.tls_issuers, roots)
    window = args.start, args.end
    with connect() as connection:
        tasks = member_tasks(connection, roots, args.roster_run, window, args.roster_work / 'bodies')
        retry = transient_members(connection, tasks, window, args.observation) if args.retry_transient else set()
        result = run(connection, tasks, window, args.observation, args.work,
                     max_tasks=args.max_tasks, seconds=args.seconds, retry_gaps=bool(retry), retry_roots=retry,
                     observer=partial(observe, contexts=contexts),
                     reader_parents={child['id']: (args.roster_run, profile['member_source']['directory_root'])
                                     for child, _, profile in tasks})
        from rebuild.listings.range_member_channels import refresh_trf6_routes

        for root_task in roots:
            try:
                route = refresh_trf6_routes(connection, args.roster_run, root_task, window, result['run_id'],
                                            tasks, args.work / 'bodies', roster_bodies=args.roster_work / 'bodies')
            except (ValueError, OSError) as error:
                route = {'state': 'unavailable', 'evidence': {'reason': str(error)[:240]}}
            if route is not None:
                result['trf6_route'] = {'state': route['state'], 'evidence': route['evidence']}
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
