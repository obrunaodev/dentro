"""Atomic event-route checks and digest-linked official origins."""
from psycopg.types.json import Jsonb
from rebuild.events.proof import assess, validate
from rebuild.events.authorization_route import KIND
from rebuild.institutions.source import canonical, digest
from rebuild.listings.store import boundary


def authority(connection, policy, result):
    """Revalidate the independent institution anchor and retained exact Diario origin."""
    from rebuild.publishers.publisher import current_anchor
    current_anchor(connection, policy['publisher_policy'])
    anchor = connection.execute('''SELECT q.page_digest,r.reviewed_policy_digest FROM
        public.dentro_iaia_reader_qualification q JOIN public.dentro_iaia_publisher_relationship r
        USING (relationship_id) WHERE q.qualification_id=%s AND r.institution_id=%s''',
        (policy['diary_qualification_id'], policy['publisher_policy']['institution']['institution_id'])).fetchone()
    if (not anchor or anchor[1] != digest(canonical(policy['publisher_policy']))
            or ('diary' in result['observations'] and anchor[0] != result['observations']['diary']['sha256'])):
        raise ValueError('Current exact Diário qualification required')


def record(connection, policy, captures, failures=None, attempt=None):
    """Recompute proof before atomically retaining successful bytes and gaps."""
    boundary(connection)
    authorization = isinstance(policy, dict) and policy.get('qualification_kind') == KIND
    if authorization:
        from rebuild.events.authorization import assess as assess_authorization
        result = assess_authorization(policy, captures, failures, attempt)
    else:
        result = assess(policy, captures, failures)
    with connection.transaction():
        return _store_check(connection, policy, captures, result)


def _store_check(connection, policy, captures, result):
    policy_digest = digest(canonical(policy))
    check_id = digest(canonical([policy_digest, result]))
    if policy.get('qualification_kind') == KIND:
        from rebuild.events.authorization_store import guard_import
        if not guard_import(connection, check_id, result):
            return {'check_id': check_id, **result}
    else:
        authority(connection, policy, result)
    connection.execute('''INSERT INTO public.dentro_iaia_event_route_check
        (check_id,route_key,policy_digest,policy,result,state) VALUES (%s,%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING''', (check_id, policy['route_key'], policy_digest, Jsonb(policy), Jsonb(result), result['state']))
    for key, observation in result['observations'].items():
        connection.execute('''INSERT INTO public.dentro_iaia_institution_document(document_digest,raw_body)
            VALUES (%s,%s) ON CONFLICT DO NOTHING''', (observation['sha256'], captures[key]['raw']))
        connection.execute('''INSERT INTO public.dentro_iaia_event_route_source
            (check_id,source_key,document_digest,observation) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (check_id, key, observation['sha256'], Jsonb(observation)))
    if policy.get('qualification_kind') == KIND:
        if connection.execute('''SELECT 1 FROM public.dentro_iaia_event_route_source s
            JOIN public.dentro_iaia_institution_document d USING(document_digest)
            WHERE s.check_id=%s AND encode(sha256(d.raw_body),'hex')<>d.document_digest LIMIT 1''', (check_id,)).fetchone():
            raise ValueError('Stored authorization body differs from its content address')
    return {'check_id': check_id, **result}


def report(connection, policy):
    """Report the latest check and withhold superseded or changed-policy evidence."""
    boundary(connection)
    if isinstance(policy, dict) and policy.get('qualification_kind') == KIND:
        from rebuild.events.authorization_store import current_check
        with connection.transaction():
            connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            return current_check(connection, policy)
    validate(policy)
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        rows = connection.execute('''SELECT check_id,policy_digest,result FROM public.dentro_iaia_event_route_check
            WHERE route_key=%s ORDER BY check_sequence DESC''', (policy['route_key'],)).fetchall()
        withheld = None
        if rows:
            try:
                authority(connection, policy, rows[0][2])
            except ValueError as error:
                withheld = str(error)
    if not rows:
        return {'state': 'unqualified', 'history': [], 'active_admission': False}
    current = rows[0]
    return {'check_id': current[0], **current[2],
            'state': ('withheld_authority' if withheld else current[2]['state'])
                     if current[1] == digest(canonical(policy)) else 'withheld_policy',
            'authority_gap': withheld,
            'history': [{'check_id': row[0], 'state': 'historical'} for row in rows[1:]]}
