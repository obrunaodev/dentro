"""Refresh directory-to-publisher mappings from exact official checkpoint evidence."""
from collections import Counter
import re

from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_http import MIB, Response, SourceFailure
from rebuild.listings.range_member_pbh import department_options, match_department
from rebuild.listings.range_pbh_recruitment import ARCHIVE, HOME, NAVIGATION
from rebuild.listings.range_store import _current_locked
from rebuild.listings.store import boundary


PBH_SOURCE = 'pbh-recruitment'


def institution_id(directory_root, member):
    """Identify an institution within its own official directory."""
    native_key = member.get('native_key')
    if native_key is None:
        identity = [directory_root, member['url']]
    else:
        if not isinstance(native_key, str) or not 1 <= len(native_key) <= 2048:
            raise ValueError('Bounded directory member native key required')
        identity = [directory_root, 'native_key', native_key]
    return 'member-' + digest(canonical(identity))


def _publisher_response(result, bodies):
    matches = [row for row in result['requests'] if row['url'] == ARCHIVE and row['parent'] == NAVIGATION[-2]
               and row['status'] == 200
               and row.get('method') == 'GET']
    keys = {row.get('sha256') for row in matches}
    if len(keys) != 1 or not re.fullmatch('[a-f0-9]{64}', next(iter(keys)) or ''):
        raise SourceFailure('member_channel_publisher_capture_unverified')
    key = keys.pop()
    path = bodies / key
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 3 * MIB:
        raise SourceFailure('member_channel_publisher_body_unavailable')
    raw = path.read_bytes()
    if digest(raw) != key:
        raise SourceFailure('member_channel_publisher_body_changed')
    headers = matches[0].get('replay_headers', {})
    return Response(ARCHIVE, raw, 200, headers), key


def _match_members(members, options):
    matches = {}
    for member in members:
        try:
            key, label = match_department(options, member['url'], member['name'])
        except SourceFailure:
            continue
        matches[member['url']] = {'value': key, 'label': label}
    matches_per_option = Counter(match['value'] for match in matches.values())
    return {url: match for url, match in matches.items() if matches_per_option[match['value']] == 1}


def record_route_observation(connection, run_id, root_id, day, saved, source_key, snapshot, *, publisher=None):
    """Persist one publisher observation only while its evidence checkpoints are current."""
    boundary(connection)
    with connection.transaction():
        current = _current_locked(connection, run_id, root_id, day)
        if current is None or current != saved:
            raise ValueError('Member route checkpoint is no longer current')
        if publisher is not None:
            publisher_run, publisher_root, publisher_day, publisher_saved = publisher
            if _current_locked(connection, publisher_run, publisher_root, publisher_day) != publisher_saved:
                raise ValueError('Member route publisher checkpoint is no longer current')
        attempt, _, receipt, _ = current
        identity = root_id, day, run_id, attempt, source_key
        connection.execute('''INSERT INTO public.dentro_iaia_member_route_observation
            (root_id,window_start,roster_run,roster_attempt,source_key,roster_receipt,snapshot)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''', (*identity, receipt, Jsonb(snapshot)))
        stored = connection.execute('''SELECT snapshot
            FROM public.dentro_iaia_member_route_observation
            WHERE (root_id,window_start,roster_run,roster_attempt,source_key)=(%s,%s,%s,%s,%s)
              AND roster_receipt=%s AND snapshot=%s''', (*identity, receipt, Jsonb(snapshot))).fetchone()
        if stored is None:
            raise ValueError('Member route evidence changed within the same observation')
    return stored[0]


def refresh_pbh_routes(connection, run_id, root_id, day, saved, roster_evidence, members, bodies):
    """Observe the official PBH publisher with its existing department-match rules."""
    result = saved[3]
    if result['root_url'] != HOME:
        raise ValueError('Unexpected member channel authority')
    evidence = {**roster_evidence, 'member_count': len(members)}
    snapshot = {'version': 1, 'protocol': PBH_SOURCE, 'publisher_url': ARCHIVE, 'evidence': evidence,
                'state': 'unavailable', 'routes': []}
    try:
        if result.get('directory_coverage') is None:
            raise SourceFailure('member_channel_current_roster_unavailable')
        publisher, key = _publisher_response(result, bodies)
        evidence['publisher_sha256'] = key
        matches = _match_members(members, department_options(publisher))
        snapshot.update(state='verified', routes=[
            {'institution_id': institution_id(root_id, member), 'selector': matches[member['url']]}
            for member in members if member['url'] in matches
        ])
    except (ValueError, OSError) as error:
        evidence['reason'] = str(error)[:240]
    return record_route_observation(connection, run_id, root_id, day, saved, PBH_SOURCE, snapshot)
