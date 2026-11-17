"""Commit one immutable root checkpoint and read it without starting HTTP work."""
from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.listings.store import boundary


def previous(connection, run_id, root_id, day, *, attempt=None):
    """Read the latest attempt or an explicitly selected earlier receipt."""
    boundary(connection)
    row = connection.execute('''SELECT attempt, input_digest, receipt_digest, payload
        FROM public.dentro_iaia_date_range_checkpoint
        WHERE run_id=%s AND root_id=%s AND publication_day=%s
          AND (%s::smallint IS NULL OR attempt=%s)
        ORDER BY attempt DESC LIMIT 1''', (run_id, root_id, day, attempt, attempt)).fetchone()
    if row is not None and digest(canonical(row[3])) != row[2]:
        raise RuntimeError('Stored range checkpoint digest differs')
    return row


def commit(connection, run_id, root_id, day, attempt, input_digest, payload):
    """Retain the first completed result of a concurrent attempt atomically."""
    boundary(connection)
    receipt = digest(canonical(payload))
    with connection.transaction():
        connection.execute('''INSERT INTO public.dentro_iaia_date_range_checkpoint
            (run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (run_id, root_id, day, attempt, input_digest, receipt, Jsonb(payload)))
    stored = previous(connection, run_id, root_id, day)
    if stored is None or stored[1] != input_digest:
        raise RuntimeError('Range checkpoint input changed')
    return stored
