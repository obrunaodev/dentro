"""Track the verified recruitment entries that a daily institutional roster must revisit."""
from psycopg.types.json import Jsonb

from rebuild.events.act_snapshots_evidence import act_key
from rebuild.listings.range_active_availability import MAX_ANCHORS, pbh_anchors


def remember(connection, key, payload, act):
    """Bind only an opening that completed replay and publication in this transaction."""
    if 'active_candidates' not in payload:
        return
    for anchor in pbh_anchors({**payload, 'official_acts': [act]}):
        connection.execute('''INSERT INTO public.dentro_iaia_active_source_anchor
            (run_id,root_id,publication_day,attempt,ordinal,act_key,anchor)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (*key,act_key(act['identity']),Jsonb(anchor)))


def observed_batch(connection, root_id, day):
    """Bound prior openings per fetch and rotate through larger rosters on successive days."""
    count = connection.execute('SELECT count(*) FROM public.dentro_iaia_active_source_anchor WHERE root_id=%s',
                               (root_id,)).fetchone()[0]
    groups = max(1, (count + MAX_ANCHORS - 1) // MAX_ANCHORS)
    offset = day.toordinal() % groups * MAX_ANCHORS
    rows = connection.execute('''SELECT anchor FROM public.dentro_iaia_active_source_anchor
        WHERE root_id=%s ORDER BY act_key LIMIT %s OFFSET %s''',(root_id,MAX_ANCHORS,offset)).fetchall()
    return [row[0] for row in rows], max(0,count-len(rows))


def require_prior(connection, root_id, payload, observation):
    """Only a previously published opening can be withheld via its verified roster detail."""
    key = act_key(observation['identity'])
    record = connection.execute('SELECT anchor FROM public.dentro_iaia_active_source_anchor '
                                'WHERE root_id=%s AND act_key=%s',(root_id,key)).fetchone()
    if (record is None or record[0] not in payload.get('active_index_prior_anchors', [])
            or record[0]['source_identity'] != observation['source_identity']):
        raise ValueError('Availability check lacks the previously verified source anchor')
