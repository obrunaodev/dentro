"""Project the newest availability observation for an established official opening."""

from psycopg.types.json import Jsonb

from rebuild.catalog.availability_wire import matches_opening


def apply_availability(connection, message):
    """Withhold on same-day conflict and ignore unmatched or stale observations."""
    payload = message['payload']
    contest, evidence = payload['contest_id'], payload['observation']
    row = connection.execute('''SELECT payload FROM public.dentro_app_official_lifecycle_revision
        WHERE contest_id=%s ORDER BY revision DESC LIMIT 1''', (contest,)).fetchone()
    if row is None or not any(matches_opening(act, evidence) for act in row[0]['acts']):
        return 'denied'
    changed = connection.execute('''INSERT INTO public.dentro_app_official_availability AS current
        (contest_id,observed_on,state,message_id,observation) VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT(contest_id) DO UPDATE SET observed_on=EXCLUDED.observed_on,state=EXCLUDED.state,
            message_id=EXCLUDED.message_id,observation=EXCLUDED.observation
        WHERE EXCLUDED.observed_on>current.observed_on OR (EXCLUDED.observed_on=current.observed_on
            AND EXCLUDED.state='withheld' AND current.state='ongoing')''',
        (contest, evidence['observed_on'], evidence['state'], message['message_id'], Jsonb(evidence))).rowcount
    return 'applied' if changed else 'stale'
