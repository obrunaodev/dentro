"""Refresh directory-to-publisher mappings from exact official checkpoint evidence."""
from collections import Counter
import re

from psycopg.types.json import Jsonb

from rebuild.institutions.source import digest
from rebuild.listings.range_http import MIB, Response, SourceFailure
from rebuild.listings.range_member_pbh import department_options, match_department
from rebuild.listings.range_pbh_recruitment import ARCHIVE, HOME, NAVIGATION
from rebuild.listings.store import boundary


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


def refresh(connection, run_id, root_id, day, saved, result, members, bodies):
    """Persist an immutable observation and return only its current verified mappings."""
    boundary(connection)
    attempt, _, receipt, _ = saved
    if result['root_url'] != HOME:
        raise ValueError('Unexpected member channel authority')
    directory = result['directory_coverage']
    snapshot = {'publisher': ARCHIVE, 'directory_url': directory['url'], 'directory_sha256': directory['sha256'],
                'member_count': len(members), 'routes': {}}
    try:
        publisher, key = _publisher_response(result, bodies)
        snapshot.update(state='verified', publisher_sha256=key, routes=_match_members(members, department_options(publisher)))
    except (ValueError, OSError) as error:
        snapshot.update(state='unavailable', reason=str(error)[:240])
    identity = root_id, day, run_id, attempt
    with connection.transaction():
        connection.execute('''INSERT INTO public.dentro_iaia_member_channel_registry
            (root_id,observation_day,roster_run,roster_attempt,roster_receipt,snapshot)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''', (*identity, receipt, Jsonb(snapshot)))
        stored = connection.execute('''SELECT roster_receipt,snapshot
            FROM public.dentro_iaia_member_channel_registry
            WHERE (root_id,observation_day,roster_run,roster_attempt)=(%s,%s,%s,%s)''', identity).fetchone()
        if stored != (receipt, snapshot):
            raise ValueError('Member channel evidence changed within the same observation')
    return stored[1]
