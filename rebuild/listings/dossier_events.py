"""Resolve one current dossier event without inventorying or downloading its attachments."""

from pathlib import Path
import time

from psycopg.errors import LockNotAvailable
from psycopg.types.json import Jsonb
from pypdf.errors import PdfReadError

from rebuild.core.urls import canonical_url
from rebuild.catalog.official_publisher import _lane
from rebuild.evidence.storage import StorageError
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.listings import dossier_event_authority as authority, dossier_queue
from rebuild.listings.dossier_event_discovery import EventFetch, resolve
from rebuild.listings.dossier_event_directory import SELF_RUN
from rebuild.transport.http import SourceFailure


def read_directories(path):
    """Load explicitly reviewed issuer directory roots and their institution path scope."""
    if path is None:
        return []
    with Path(path).open('rb') as source:
        raw = source.read(65537)
    if len(raw) > 65536:
        raise ValueError('Institution directory configuration exceeds byte budget')
    value = decode(raw)
    entries = value.get('directories') if isinstance(value, dict) else None
    if not isinstance(entries, list) or len(entries) > 100:
        raise ValueError('Bounded institution directories required')
    for item in entries:
        if (not isinstance(item, dict) or not {'issuer', 'root', 'scope'} <= item.keys()
                or item.keys() - {'issuer', 'root', 'scope', 'reader', 'browser_exact'}
                or item.get('reader') not in (None, 'pbh', *SELF_RUN)
                or not isinstance(item['issuer'], str) or not 0 < len(item['issuer']) <= 160
                or any(canonical_url(item[key]) != item[key] or '?' in item[key] for key in ('root', 'scope'))):
            raise ValueError('Invalid institution directory entry')
        urls = item.get('browser_exact', [])
        if (not isinstance(urls, list) or len(urls) > 8
                or any(canonical_url(url) != url for url in urls)):
            raise ValueError('Invalid exact browser grants')
    return entries


def _finish_locked(connection, job, before, proof):
    if before is not None:
        work, _ = before
        if work and 'legacy_recovery' in work['approval']:
            # Legacy withdrawals serialize on the transfer lane before this final approval check.
            _lane(connection)
        try:
            if authority.current(connection, job) != before:
                return 'held'
        except SourceFailure:
            return 'held'
    resolved = proof['state'] == 'resolved'
    state = 'event_resolved' if resolved else 'pending' if job.attempts < 3 else 'partial'
    result = connection.execute('''UPDATE public.dentro_iaia_dossier_queue SET state=%s,issue=%s,
        lease=NULL,leased_until=NULL,next_attempt=clock_timestamp()+interval '30 minutes'
        WHERE contest_id=%s AND generation=%s AND lease=%s AND leased_until>clock_timestamp()''',
        (state, proof.get('issue'), job.contest_id, job.generation, job.token))
    if result.rowcount != 1:
        return 'held'
    checksum = digest(canonical(proof))
    connection.execute('''INSERT INTO public.dentro_iaia_dossier_event_resolution
        (contest_id,generation,attempt,proof,proof_digest) VALUES (%s,%s,%s,%s,%s)''',
        (job.contest_id, job.generation, job.attempts, Jsonb(proof), checksum))
    if resolved and before[1] is not None:
        from rebuild.listings.source_url_registry import record_dossier_event

        record_dossier_event(connection,before[1],proof['event'],job.generation,job.attempts,checksum)
    return state


def finish(connection, job, before, proof):
    """Store a receipt against its exact generation, attempt and unexpired lease."""
    receipt = {**proof, 'authority': {'act_revision': job.act_revision, 'candidate_id': job.candidate_id,
                                      'edition_digest': job.edition_digest}}
    if before is None and receipt['state'] == 'resolved':
        raise ValueError('Resolved event requires exact current approved authority')
    try:
        with connection.transaction():
            return _finish_locked(connection, job, before, receipt)
    except LockNotAvailable:
        return 'held'


def run_one(connection, artifacts, storage, directories, *, contest_id=None, network=None):
    """Lease a contest, resolve its public event and preserve the independently retained source trail."""
    job = dossier_queue.claim(connection, contest_id=contest_id)
    if job is None:
        return {'state': 'idle'}
    artifacts = Path(artifacts)
    before, fetch = None, None
    try:
        with connection.transaction():
            before = authority.current(connection, job)
            work, snapshot = before
            expected, act = authority.prepare(connection, work, snapshot)
            appointment = authority.linked_appointment(snapshot, act)
        root = work['candidate']['source_url'] if work else act['source']['url']
        evidence = artifacts / 'dossier-events'
        evidence.mkdir(mode=0o700, parents=True, exist_ok=True)
        fetch = EventFetch(root, evidence, time.monotonic() + 90, network=network)
        source = authority.source_for(work, act, artifacts, storage, fetch)
        if source['url'] != fetch.root and work is not None:
            fetch.grant(source['url'])
            fetch.seen.add(source['url'])
        appointment_source = None
        if appointment:
            appointment_source = authority.act_source(appointment, fetch, parent=source['url'])
            appointment_source['act_key'] = act_key(appointment['identity'])
        proof = resolve(expected, source, fetch, directories=directories, appointment=appointment_source)
    except LockNotAvailable:
        return {'contest_id': str(job.contest_id), 'generation': job.generation, 'state': 'held'}
    except (OSError, ValueError, PdfReadError, StorageError) as error:
        proof = {'state': 'pending', 'issue': str(error)[:240],
                 'receipts': fetch.receipts if fetch is not None else []}
    state = finish(connection, job, before, proof)
    result = {'contest_id': str(job.contest_id), 'generation': job.generation, 'state': state}
    return {**result, 'issue': proof['issue']} if 'issue' in proof else result
