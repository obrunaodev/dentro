"""Retain signed official originals independently of extraction and workplace analysis."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from rebuild.catalog import lifecycle_wire, wire
from rebuild.events.lifecycle_document_scope import is_original_document
from rebuild.evidence.spool import MAX_REVIEWED_PDF_BYTES, replay_spool
from rebuild.evidence.storage import StorageError, bounded_html
from rebuild.institutions.source import digest
from rebuild.listings.dossier_event_discovery import EventFetch
from rebuild.listings.dossier_original_components import reconcile as reconcile_components
from rebuild.listings.range_handoff import _body


_JOBS = 'public.dentro_iaia_original_acquisition'
_CURSOR = 'public.dentro_iaia_original_cursor'
_KEY = '(contest_id,source_url,content_digest)=(%s,%s,%s)'


def acquire(source, storage, artifacts, retained, deadline, *, network=None):
    """Recover the pinned bytes from our copies before requesting that exact official URL."""
    checksum, url = source['document_digest'], source['url']
    raw = storage.read(checksum)
    if raw is not None:
        if digest(raw) != checksum:
            raise StorageError('Archived original digest differs')
        return raw
    for directory in retained:
        try:
            raw = _body(Path(directory).resolve(), checksum, MAX_REVIEWED_PDF_BYTES)
        except FileNotFoundError:
            continue
        break
    else:
        response = EventFetch(url, artifacts, deadline, network=network)(url, limit=MAX_REVIEWED_PDF_BYTES)
        if response.url != url or digest(response.raw) != checksum:
            raise ValueError('Signed original URL or bytes differ')
        raw = response.raw
    if raw.startswith(b'%PDF-'):
        spool = replay_spool(raw, deadline, MAX_REVIEWED_PDF_BYTES)
        try:
            storage.ensure_spooled(spool, deadline=deadline)
        finally:
            spool.close()
    elif storage.ensure_opaque(raw) != checksum:
        raise StorageError('Stored original digest differs')
    return raw


def _seed(connection):
    # One cursor covers old and new signed revisions, including ones superseded between scheduler ticks.
    with connection.transaction():
        connection.execute(f'INSERT INTO {_CURSOR} DEFAULT VALUES ON CONFLICT DO NOTHING')
        cursor = connection.execute(f'SELECT after_sequence FROM {_CURSOR} FOR UPDATE').fetchone()[0]
        rows = connection.execute("""SELECT o.sequence,o.contest_id,s.snapshot,o.envelope,o.envelope_digest
            FROM public.dentro_iaia_official_act_outbox o JOIN public.dentro_iaia_official_act_snapshot s
            USING (contest_id,revision) WHERE sequence>%s ORDER BY sequence LIMIT 8""", (cursor,)).fetchall()
        for sequence, contest, snapshot, envelope, fingerprint in rows:
            lifecycle_wire.validate_envelope(envelope)
            if wire.digest(envelope) != fingerprint or lifecycle_wire.public_snapshot(snapshot) != envelope['payload']:
                raise ValueError('Original archive input differs from signed snapshot')
            for act in snapshot['acts']:
                if is_original_document(act):
                    source = act['source']
                    connection.execute(f"""INSERT INTO {_JOBS}(contest_id,source_url,content_digest,sequence)
                        VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                        (contest, source['url'], source['document_digest'], sequence))
        if rows:
            connection.execute(f'UPDATE {_CURSOR} SET after_sequence=%s', (rows[-1][0],))


def _record(connection, key, raw):
    with connection.transaction():
        connection.execute("""INSERT INTO public.dentro_iaia_dossier_body VALUES (%s,%s)
            ON CONFLICT DO NOTHING""", (key[2], len(raw)))
        form = None
        if raw.startswith(b'%PDF-') and b'%%EOF' in raw[-1024:]:
            form = 'pdf'
        elif bounded_html(raw):
            form = 'html'
        # This only schedules validation. Search must still prove the page and its act scope.
        if form:
            connection.execute("""INSERT INTO public.dentro_iaia_dossier_extraction_document (content_digest,format)
                VALUES (%s,%s) ON CONFLICT DO NOTHING""", (key[2], form))
        connection.execute(f"""UPDATE {_JOBS} SET state='archived',byte_count=%s,issue=NULL
            WHERE {_KEY}""", (len(raw), *key))


def advance(connection, storage, artifacts, retained=(), *, network=None):
    """Advance one independent original under the scheduler lock and a bounded retry budget."""
    _seed(connection)
    reconcile_components(connection)
    with connection.transaction():
        job = connection.execute(f"""SELECT contest_id,source_url,content_digest,attempts FROM {_JOBS}
            WHERE state='pending' AND next_attempt<=clock_timestamp()
            ORDER BY next_attempt,sequence,content_digest LIMIT 1 FOR UPDATE""").fetchone()
        if job is None:
            return 'idle'
        key, attempts = job[:3], job[3]
        # A crash before recording an outcome leaves an eligible retry after the claim expires.
        connection.execute(f"""UPDATE {_JOBS} SET next_attempt=clock_timestamp()+interval '5 minutes'
            WHERE {_KEY}""", key)
    try:
        with TemporaryDirectory(dir=artifacts) as tmp:
            raw = acquire({'url':key[1], 'document_digest':key[2]}, storage, Path(tmp), retained,
                          monotonic()+15, network=network)
    except (OSError, ValueError, StorageError) as error:
        state = 'held' if attempts+1 == 3 else 'pending'
        connection.execute(f"""UPDATE {_JOBS} SET state=%s,issue=%s,attempts=attempts+1,
            next_attempt=clock_timestamp()+(attempts+1)*interval '5 minutes' WHERE {_KEY}""",
            (state, str(error)[:240], *key))
        return state
    _record(connection, key, raw)
    return 'archived'
