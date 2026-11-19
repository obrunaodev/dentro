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


def expire(connection, *, vision, scope=None):
    """Make the last interrupted lease visible without reclaiming exhausted work."""
    if not vision:
        connection.execute(f"""UPDATE {_DOCUMENT} SET state='unresolved',issue='document_lease_exhausted',
            lease=NULL,leased_until=NULL WHERE state='pending' AND attempts=3 AND leased_until<=clock_timestamp()""")
    state = "state='vision_pending' AND vision_attempts=1" if vision else (
        "state IN ('pending','cpu_failed') AND cpu_attempts=3")
    clause, scoped = _scope(scope)
    connection.execute(f"""UPDATE {_UNIT} SET state='unresolved',issue=%s,lease=NULL,leased_until=NULL
        WHERE {state} AND leased_until<=clock_timestamp() {clause}
          AND (%s=FALSE OR coalesce(vision_candidate->>'policy_revision', '') NOT IN ('2','3'))""",
        ('vision_lease_exhausted' if vision else 'cpu_lease_exhausted', *scoped, vision))

    if vision:
        # A charged crop may have reached the model before interruption. Its
        # saved placeholder advances the cursor without replaying that crop.
        connection.execute(f"""UPDATE {_UNIT} SET vision_attempts=0,lease=NULL,leased_until=NULL
            WHERE {state} AND leased_until<=clock_timestamp() {clause}
              AND vision_candidate->>'policy_revision' IN ('2','3')""", scoped)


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


def _scope(scope):
    if scope is None:
        return '', ()
    return ('AND (content_digest,unit) IN (SELECT * FROM unnest(%s::char(64)[],%s::smallint[]))',
            tuple(list(column) for column in zip(*scope)))


def claim_unit(connection, *, vision, preferred=None, scope=None):
    """Lease one pending page in its lane without revisiting completed pages."""
    charge = '' if vision else 'cpu_attempts=u.cpu_attempts+1,'
    clause, scoped = _scope(scope)
    state = "state='vision_pending' AND vision_attempts<1" if vision else (
        "state IN ('pending','cpu_failed') AND cpu_attempts<3")
    return connection.execute(f"""WITH due AS (
        SELECT content_digest,unit FROM {_UNIT}
        WHERE {state} AND (lease IS NULL OR leased_until<=clock_timestamp()) {clause}
        ORDER BY (content_digest=%s) DESC NULLS LAST, cpu_attempts,content_digest,unit
        LIMIT 1 FOR UPDATE SKIP LOCKED)
        UPDATE {_UNIT} u SET {charge}lease=%s,leased_until=clock_timestamp()+interval '3 minutes'
        FROM due,{_DOCUMENT} d,{_BODY} b WHERE (u.content_digest,u.unit)=(due.content_digest,due.unit)
          AND u.content_digest=d.content_digest AND u.content_digest=b.content_digest
        RETURNING u.content_digest,u.unit,d.format,b.byte_count,d.unit_count,u.lease""",
        (*scoped,preferred,uuid4())).fetchone()


def vision_cpu_evidence(connection, task):
    """Read the unresolved CPU evidence fenced by this exact page lease."""
    checksum, unit, _, _, _, token = task
    return connection.execute(f"""SELECT decision,method,method_version,issue,text_content FROM {_UNIT}
        WHERE content_digest=%s AND unit=%s AND state='vision_pending' AND {_LEASE}""",
        (checksum,unit,token)).fetchone()


def vision_progress(connection, task):
    """Read the crop checkpoints fenced by this exact page lease."""
    checksum, unit, _, _, _, token = task
    row = connection.execute(f"""SELECT vision_candidate FROM {_UNIT}
        WHERE content_digest=%s AND unit=%s AND state='vision_pending' AND {_LEASE}""",
        (checksum,unit,token)).fetchone()
    return row[0] if row else None


def resume_legacy_vision(connection, scope):
    """Reopen scoped version-one samples while retaining the original review evidence."""
    clause, scoped = _scope(scope)
    if not scoped:
        raise ValueError('Explicit legacy page scope required')
    return connection.execute(f"""UPDATE {_UNIT} SET state='vision_pending',vision_attempts=0,
        vision_candidate=jsonb_build_object('legacy_sample',vision_candidate)
        WHERE state='unresolved' AND lease IS NULL {clause}
          AND decision ? 'ocr_candidate_sha256' AND vision_candidate->>'method'='qwen-pixel'
          AND NOT vision_candidate ? 'policy_revision'""", scoped).rowcount


def resume_table_rows(connection, scope):
    """Reopen explicit completed v2 pages for CPU row review and keep the complete prior receipt."""
    if not scope or len(scope) > 100:
        raise ValueError('Explicit table row page scope required')
    clause, scoped = _scope(scope)
    return connection.execute(f"""UPDATE {_UNIT} SET state='vision_pending',vision_attempts=0,
        vision_candidate=jsonb_build_object('prior_region_run',vision_candidate)
        WHERE state='unresolved' AND lease IS NULL {clause}
          AND decision->>'ocr_candidate_sha256'=vision_candidate->>'source_ocr_sha256'
          AND vision_candidate->>'policy_revision'='2'
          AND vision_candidate->>'state'='unresolved'
          AND vision_candidate->'all_unread_regions_validated'='false'::jsonb
          AND CASE WHEN jsonb_typeof(vision_candidate->'regions')='array'
              THEN jsonb_array_length(vision_candidate->'regions')::text=vision_candidate->>'region_count'
              ELSE FALSE END""", scoped).rowcount


def resume_table_cells(connection, scope, *, clipped_only=False, independent=False, exact_glyphs=False,
                       layout=False, remaining=False, headers=False):
    """Queue a scoped CPU cell replay, optionally applying one additional proof stage."""
    if not scope or len(scope) > 100 or sum((clipped_only, independent, exact_glyphs, layout, remaining, headers)) > 1:
        raise ValueError('Explicit table cell page scope required')
    clause, scoped = _scope(scope)
    prior_version = 8 if headers else 7 if remaining else 6 if layout else 5 if exact_glyphs else 4 if independent else 3
    prior_method = 'qwen-pixel' if prior_version == 3 else 'table-cell-replay'
    return connection.execute(f"""UPDATE {_UNIT} SET state='vision_pending',vision_attempts=0,
        vision_candidate=jsonb_build_object('policy_revision',%s::integer,'prior_region_run',vision_candidate,
                                            'prior_vision_attempts',vision_attempts)
        WHERE state='unresolved' AND lease IS NULL {clause}
          AND decision->>'ocr_candidate_sha256'=vision_candidate->>'source_ocr_sha256'
          AND vision_candidate->>'policy_revision'=%s AND vision_candidate->>'method'=%s
          AND vision_candidate->>'state'='unresolved'
          AND vision_candidate->'all_unread_regions_validated'='false'::jsonb
          AND CASE WHEN jsonb_typeof(vision_candidate->'regions')='array'
              THEN jsonb_array_length(vision_candidate->'regions')::text=vision_candidate->>'region_count'
              ELSE FALSE END
          AND (NOT %s OR vision_candidate @? '$.regions[*].table_rows.issue ? (
              @ == "row_ink_reaches_top_or_bottom" || @ == "row_ink_reaches_left_or_right")')
          """, (prior_version+1,*scoped,str(prior_version),prior_method,clipped_only)).rowcount


def defer_vision(connection, task, receipt, seconds):
    """Persist a preflight wait without starting or charging a model attempt."""
    checksum, unit, _, _, _, token = task
    row = connection.execute(f"""UPDATE {_UNIT} SET vision_candidate=%s,
        leased_until=clock_timestamp()+%s*interval '1 second'
        WHERE content_digest=%s AND unit=%s AND state='vision_pending' AND vision_attempts=0
          AND {_LEASE} RETURNING state""", (Jsonb(receipt),seconds,checksum,unit,token)).fetchone()
    return 'waiting' if row else 'held'


def charge_vision(connection, task, evidence, receipt):
    """Commit the exact possible model attempt before sending any request pixels."""
    checksum, unit, _, _, _, token = task
    return connection.execute(f"""UPDATE {_UNIT} SET vision_attempts=1,vision_candidate=%s
        WHERE content_digest=%s AND unit=%s AND state='vision_pending' AND vision_attempts=0
          AND {_LEASE} AND decision IS NOT DISTINCT FROM %s
          AND method IS NOT DISTINCT FROM %s AND method_version IS NOT DISTINCT FROM %s
          AND issue IS NOT DISTINCT FROM %s AND text_content IS NOT DISTINCT FROM %s
        RETURNING state""", (Jsonb(receipt),checksum,unit,token,Jsonb(evidence[0]),*evidence[1:])).fetchone() is not None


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


def save_vision(connection, task, candidate, *, attempted, evidence, complete=True, text=None, previous=None):
    """Fence the crop checkpoint and publish repaired page text with its readiness."""
    checksum, unit, _, _, _, token = task
    state = 'indexed' if text is not None else 'unresolved' if complete else 'vision_pending'
    revision = candidate.get('policy_revision')
    version = str(revision) if revision in (4, 5, 6, 7, 8, 9) else '2'
    row = connection.execute(f"""UPDATE {_UNIT} SET vision_candidate=%s, state=%s,
        vision_attempts=CASE WHEN %s THEN vision_attempts ELSE 0 END,
        text_content=coalesce(%s,text_content),
        method=CASE WHEN %s THEN 'validated-dossier-regions' ELSE method END,
        method_version=CASE WHEN %s THEN %s ELSE method_version END,
        issue=CASE WHEN %s THEN NULL ELSE issue END,lease=NULL,leased_until=NULL
        WHERE content_digest=%s AND unit=%s AND {_LEASE}
          AND state='vision_pending' AND vision_attempts=%s AND decision IS NOT DISTINCT FROM %s
          AND method IS NOT DISTINCT FROM %s AND method_version IS NOT DISTINCT FROM %s
          AND issue IS NOT DISTINCT FROM %s AND text_content IS NOT DISTINCT FROM %s
          AND (NOT %s OR vision_candidate IS NOT DISTINCT FROM %s)
        RETURNING state""",
        (Jsonb(candidate),state,complete,text,text is not None,text is not None,version,text is not None,
         checksum,unit,token,int(attempted),Jsonb(evidence[0]),*evidence[1:],previous is not None,
         Jsonb(previous))).fetchone()
    return row[0] if row else 'held'
