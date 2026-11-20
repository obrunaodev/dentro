"""Track the verified recruitment entries that a daily institutional roster must revisit."""
from psycopg.types.json import Jsonb

from rebuild.events.act_snapshots_evidence import act_key
from rebuild.listings.range_active_availability import MAX_ANCHORS, pbh_anchors
from rebuild.listings.range_unimontes_active import UNIMONTES_ROOT, roster_anchor


def remember(connection, key, payload, act):
    """Bind only an opening that completed replay and publication in this transaction."""
    if payload.get('root_url') == UNIMONTES_ROOT:
        if act['lifecycle'] != 'edital_published':
            return
        anchors = [roster_anchor(act)]
    elif 'active_candidates' in payload:
        anchors = pbh_anchors({**payload, 'official_acts': [act]})
    else:
        return
    for anchor in anchors:
        connection.execute('''INSERT INTO public.dentro_iaia_active_source_anchor
            (run_id,root_id,publication_day,attempt,ordinal,act_key,anchor)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (*key,act_key(act['identity']),Jsonb(anchor)))


def _restore_roster_anchors(connection, root_id):
    # Old checkpoints delivered replayed openings before this roster had a prior-opening store.
    rows = connection.execute('''SELECT DISTINCT ON (binding.act_key)
            job.run_id,job.root_id,job.publication_day,job.attempt,job.ordinal,opening.act
        FROM public.dentro_iaia_official_act_intake job
        JOIN public.dentro_iaia_date_range_checkpoint checkpoint USING (run_id,root_id,publication_day,attempt)
        CROSS JOIN LATERAL (SELECT checkpoint.payload->'official_acts'->job.ordinal AS act) opening
        JOIN public.dentro_iaia_official_act_contest binding ON binding.identity=opening.act->'identity'
        LEFT JOIN public.dentro_iaia_active_source_anchor anchor ON anchor.root_id=job.root_id AND anchor.act_key=binding.act_key
        WHERE job.root_id=%s AND job.state='delivered_to_outbox' AND checkpoint.payload->>'root_url'=%s
            AND opening.act->>'lifecycle'='edital_published' AND anchor.act_key IS NULL
        ORDER BY binding.act_key,job.publication_day,job.run_id,job.attempt,job.ordinal LIMIT %s''',
                              (root_id, UNIMONTES_ROOT, MAX_ANCHORS)).fetchall()
    with connection.transaction():
        for *key, act in rows:
            remember(connection, key, {'root_url': UNIMONTES_ROOT}, act)


def observed_batch(connection, root_id, day, *, roster=False):
    """Bound prior openings per fetch and rotate through larger rosters on successive days."""
    if roster:
        _restore_roster_anchors(connection, root_id)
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
