"""Persist bounded digest/page work and fence each committed attempt."""
from contextlib import contextmanager
from uuid import uuid4

from psycopg.types.json import Jsonb

_DOCUMENT = 'public.dentro_iaia_dossier_extraction_document'
_UNIT = 'public.dentro_iaia_dossier_extraction_unit'
_ATTACHMENTS = 'public.dentro_iaia_dossier_inventory_attachment'
_BODY = 'public.dentro_iaia_dossier_body'
_QUEUE = 'public.dentro_iaia_dossier_queue'
_LEASE = 'lease=%s AND leased_until>clock_timestamp()'
_CPU, _GPU = (174648508, 1), (174648508, 2)


@contextmanager
def slot(connection, *, vision):
    """Hold one physical worker slot per lane through the bounded compute and commit."""
    key = _GPU if vision else _CPU
    acquired = connection.execute('SELECT pg_try_advisory_lock(%s,%s)', key).fetchone()[0]
    try:
        yield acquired
    finally:
        if acquired:
            connection.execute('SELECT pg_advisory_unlock(%s,%s)', key)


def seed(connection, *, limit=50):
    """Enqueue recent acquired D03 bytes once under their exact content digest."""
    connection.execute(f"""INSERT INTO {_DOCUMENT} (content_digest,format)
        SELECT a.content_digest,min(a.listing->>'format')
        FROM {_ATTACHMENTS} a JOIN {_QUEUE} q USING (contest_id,generation)
        WHERE q.state='event_resolved' AND a.state='acquired' AND a.listing->>'format' IN ('pdf','html')
          AND NOT EXISTS (SELECT 1 FROM {_DOCUMENT} d WHERE d.content_digest=a.content_digest)
        GROUP BY a.content_digest HAVING count(DISTINCT a.listing->>'format')=1
        ORDER BY a.content_digest LIMIT %s ON CONFLICT DO NOTHING""", (limit,))


def expire(connection, *, vision):
    """Make the last interrupted lease visible without reclaiming exhausted work."""
    if not vision:
        connection.execute(f"""UPDATE {_DOCUMENT} SET state='unresolved',issue='document_lease_exhausted',
            lease=NULL,leased_until=NULL WHERE state='pending' AND attempts=3 AND leased_until<=clock_timestamp()""")
    state = "state='vision_pending' AND vision_attempts=1" if vision else (
        "state IN ('pending','cpu_failed') AND cpu_attempts=3")
    connection.execute(f"""UPDATE {_UNIT} SET state='unresolved',issue=%s,lease=NULL,leased_until=NULL
        WHERE {state} AND leased_until<=clock_timestamp()""",
        ('vision_lease_exhausted' if vision else 'cpu_lease_exhausted',))


def claim_document(connection):
    """Lease one document metadata task, excluding already inspected objects."""
    return connection.execute(f"""WITH due AS (
        SELECT content_digest FROM {_DOCUMENT}
        WHERE state='pending' AND attempts<3 AND (lease IS NULL OR leased_until<=clock_timestamp())
        ORDER BY attempts,content_digest LIMIT 1 FOR UPDATE SKIP LOCKED)
        UPDATE {_DOCUMENT} d SET attempts=d.attempts+1,lease=%s,leased_until=clock_timestamp()+interval '3 minutes'
        FROM due,{_BODY} b WHERE d.content_digest=due.content_digest AND b.content_digest=d.content_digest
        RETURNING d.content_digest,d.format,b.byte_count,d.lease""", (uuid4(),)).fetchone()


def save_document(connection, task, *, units=None, issue=None):
    """Publish the verified unit count and enroll each page as one atomic operation."""
    checksum, _, _, token = task
    with connection.transaction():
        updated = connection.execute(f"""UPDATE {_DOCUMENT} SET unit_count=%s,issue=%s,
            state=CASE WHEN %s THEN 'ready' WHEN attempts>=3 THEN 'unresolved' ELSE 'pending' END,
            lease=NULL,leased_until=NULL
            WHERE content_digest=%s AND {_LEASE} RETURNING state""",
            (units,issue,units is not None,checksum,token)).fetchone()
        if updated is None:
            return 'held'
        if units is not None:
            connection.execute(f'INSERT INTO {_UNIT} (content_digest,unit) SELECT %s,generate_series(1,%s)',
                               (checksum,units))
        return updated[0]


def claim_unit(connection, *, vision, preferred=None):
    """Lease one pending page in its lane without revisiting completed pages."""
    attempts = 'vision_attempts' if vision else 'cpu_attempts'
    state = "state='vision_pending' AND vision_attempts<1" if vision else (
        "state IN ('pending','cpu_failed') AND cpu_attempts<3")
    return connection.execute(f"""WITH due AS (
        SELECT content_digest,unit FROM {_UNIT}
        WHERE {state} AND (lease IS NULL OR leased_until<=clock_timestamp())
        ORDER BY (content_digest=%s) DESC NULLS LAST, cpu_attempts,content_digest,unit
        LIMIT 1 FOR UPDATE SKIP LOCKED)
        UPDATE {_UNIT} u SET {attempts}=u.{attempts}+1,lease=%s,leased_until=clock_timestamp()+interval '3 minutes'
        FROM due,{_DOCUMENT} d,{_BODY} b WHERE (u.content_digest,u.unit)=(due.content_digest,due.unit)
          AND u.content_digest=d.content_digest AND u.content_digest=b.content_digest
        RETURNING u.content_digest,u.unit,d.format,b.byte_count,d.unit_count,u.lease""",
        (preferred,uuid4())).fetchone()


def save_cpu(connection, task, result):
    """Checkpoint a CPU observation, exhausting only the individual page's retry budget."""
    checksum, unit, _, _, _, token = task
    row = connection.execute(f"""UPDATE {_UNIT} SET method=%s,method_version=%s,text_content=%s,
        issue=%s,decision=%s,lease=NULL,leased_until=NULL,
        state=CASE WHEN %s='cpu_failed' AND cpu_attempts>=3 THEN %s ELSE %s END
        WHERE content_digest=%s AND unit=%s AND {_LEASE} RETURNING state""",
        (result.method,result.version,result.text,result.issue,Jsonb(result.decision),
         result.state,'vision_pending' if result.decision.get('vision_eligible') else 'unresolved',
         result.state,checksum,unit,token)).fetchone()
    return row[0] if row else 'held'


def save_vision(connection, task, candidate):
    """Retain Qwen's observation for review while preserving the prior CPU decision and text."""
    checksum, unit, _, _, _, token = task
    row = connection.execute(f"""UPDATE {_UNIT} SET vision_candidate=%s,
        lease=NULL,leased_until=NULL,state='unresolved'
        WHERE content_digest=%s AND unit=%s AND {_LEASE} RETURNING state""",
        (Jsonb(candidate),checksum,unit,token)).fetchone()
    return row[0] if row else 'held'
