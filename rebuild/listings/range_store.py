"""Commit one immutable root checkpoint and read it without starting HTTP work."""
from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.listings.store import boundary


def _lookup(connection, run_id, root_id, day, attempt=None):
    row = connection.execute('''SELECT attempt, input_digest, receipt_digest, payload
        FROM public.dentro_iaia_date_range_checkpoint
        WHERE run_id=%s AND root_id=%s AND publication_day=%s
          AND (%s::smallint IS NULL OR attempt=%s)
        ORDER BY attempt DESC LIMIT 1''', (run_id, root_id, day, attempt, attempt)).fetchone()
    if row is not None and digest(canonical(row[3])) != row[2]:
        raise RuntimeError('Stored range checkpoint digest differs')
    return row


def previous(connection, run_id, root_id, day, *, attempt=None):
    """Read the latest attempt or an explicitly selected earlier receipt."""
    boundary(connection)
    return _lookup(connection,run_id,root_id,day,attempt)


def _lock_day(connection, run_id, root_id, day):
    # A row lock on attempt 1 cannot fence an insert of attempt 2.
    key = digest(canonical([run_id,root_id,day.isoformat()]))
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313086))',(key,))


def _current_locked(connection, run_id, root_id, day):
    _lock_day(connection,run_id,root_id,day)
    return _lookup(connection,run_id,root_id,day)


def commit(connection, run_id, root_id, day, attempt, input_digest, payload):
    """Retain the first completed result of a concurrent attempt atomically."""
    boundary(connection)
    receipt = digest(canonical(payload))
    with connection.transaction():
        _lock_day(connection,run_id,root_id,day)
        connection.execute('''INSERT INTO public.dentro_iaia_date_range_checkpoint
            (run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (run_id, root_id, day, attempt, input_digest, receipt, Jsonb(payload)))
        if any(payload.get(key) for key in ('official_acts', 'official_act_availability', 'official_joint_openings',
                                           'official_organizer_updates', 'official_sinj_followups')):
            # Append joint references after existing acts and availability to preserve their offsets.
            connection.execute('''INSERT INTO public.dentro_iaia_official_act_intake
                (run_id,root_id,publication_day,attempt,ordinal)
                SELECT run_id,root_id,publication_day,attempt,n FROM public.dentro_iaia_date_range_checkpoint
                CROSS JOIN LATERAL generate_series(0,coalesce(jsonb_array_length(payload->'official_acts'),0)
                    +coalesce(jsonb_array_length(payload->'official_act_availability'),0)
                    +coalesce(jsonb_array_length(payload->'official_joint_openings'),0)
                    +coalesce(jsonb_array_length(payload->'official_organizer_updates'),0)
                    +coalesce(jsonb_array_length(payload->'official_sinj_followups'),0)-1) n
                WHERE run_id=%s AND root_id=%s AND publication_day=%s AND attempt=%s
                ON CONFLICT DO NOTHING''',(run_id,root_id,day,attempt))
        stored = _lookup(connection,run_id,root_id,day)
        if stored is None or stored[1] != input_digest:
            raise RuntimeError('Range checkpoint input changed')
    return stored
