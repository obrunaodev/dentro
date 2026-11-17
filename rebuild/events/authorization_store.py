"""Project the latest authorization review and its retained origins in the caller's snapshot."""
from psycopg.types.json import Jsonb
from rebuild.events.authorization_route import KIND, directory
from rebuild.institutions.source import canonical, digest


def current_check(connection, policy):
    """Withhold an authorization whose current policy, check identity or linked origins changed."""
    root_url, sources = directory(policy)
    key = policy['route_key']
    base = {'qualification_kind': KIND, 'route_key': key, 'state': 'unqualified', 'active_admission': False,
            'continuous_range': None, 'issuer': policy['authorization']['issuer'], 'authorization': None,
            'observations': {}, 'gaps': []}
    row = connection.execute('''SELECT check_id,state,policy_digest,policy=%s,checked_at,
            CASE WHEN octet_length(result::text)<=131072 THEN result END
        FROM public.dentro_iaia_event_route_check
        WHERE route_key=%s ORDER BY check_sequence DESC LIMIT 1''', (Jsonb(policy), key)).fetchone()
    if row is None:
        return {**base, 'gaps': [{'reason': 'No stored authorization check'}]}
    check, state, policy_sha, same_policy, checked, result = row
    base.update(check_id=check, checked_at=checked.isoformat(), state='withheld')
    if not same_policy or policy_sha != digest(canonical(policy)):
        return {**base, 'gaps': [{'reason': 'Latest check used a different reviewed policy'}]}
    if (not isinstance(result, dict) or check != digest(canonical([policy_sha, result]))
            or result.get('state') != state or result.get('qualification_kind') != KIND or result.get('route_key') != key):
        return {**base, 'gaps': [{'reason': 'Stored authorization check identity differs'}]}
    observed = result['observations']
    edges = connection.execute('''SELECT s.source_key,s.document_digest,s.observation
        FROM public.dentro_iaia_event_route_source s JOIN public.dentro_iaia_institution_document d
          ON d.document_digest=s.document_digest WHERE s.check_id=%s LIMIT 17''', (check,)).fetchall()
    if (not observed.keys() <= set(sources) or {k for k, _, _ in edges} != observed.keys()
            or any(sha != observed[k]['sha256'] or receipt != observed[k] for k, sha, receipt in edges)):
        return {**base, 'gaps': [{'reason': 'Current authorization source bindings differ'}]}
    if state == 'qualified' and (observed.keys() != set(sources) or observed['directory']['url'] != root_url
                                 or not result['authorization'] or result['gaps']):
        return {**base, 'gaps': [{'reason': 'Qualified check lacks the complete reviewed directory route'}]}
    return {**base, **result}


def guard_import(connection, check_id, result):
    """Serialize advancing observations and give a simultaneous failed check precedence."""
    key = result['route_key']
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,44))', (key,))
    if connection.execute('SELECT 1 FROM public.dentro_iaia_event_route_check WHERE check_id=%s', (check_id,)).fetchone():
        return False
    finished = result['attempt']['finished_at']
    latest = connection.execute('''SELECT (result->'attempt'->>'finished_at')::timestamptz > %s::timestamptz,
            (result->'attempt'->>'finished_at')::timestamptz = %s::timestamptz, state, result->>'qualification_kind'
        FROM public.dentro_iaia_event_route_check WHERE route_key=%s ORDER BY check_sequence DESC LIMIT 1''',
        (finished, finished, key)).fetchone()
    if latest and (latest[3] != KIND or latest[0] is None):
        raise ValueError('Route already has a check under a different qualification protocol')
    if latest and (latest[0] or (latest[1] and latest[2] == 'unresolved' and result['state'] == 'qualified')):
        raise ValueError('Stale authorization capture cannot supersede the latest check')
    return True
