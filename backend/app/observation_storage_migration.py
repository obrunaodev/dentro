"""Plan bounded, resumable representation work without converting historical observations."""
from dataclasses import dataclass, field
import json
import math
import time
import uuid

from .ingestion_storage import encode, identifier
from .observation_content import StorageCodecError, UnresolvedObservation, prepare_observation, storage_policy
from .observation_storage import StorageContention, load_observation, recheck_observation

MAX_ROWS = 100
MAX_BYTES = 32 * 1024 * 1024
MAX_SECONDS = 120
MAX_BATCHES = 20
_SEAL = object()


@dataclass(frozen=True)
class PlanningTurn:
    """Retain a sealed read-to-commit checkpoint and bounded verified row receipts."""
    migration: dict
    items: tuple
    cursor: int
    input_bytes: int
    seal: object = field(repr=False)


def _limits(rows, byte_limit):
    if type(rows) is not int or not 1 <= rows <= MAX_ROWS:
        raise ValueError('Observation migration row limit must be between 1 and 100')
    if type(byte_limit) is not int or not 1 <= byte_limit <= MAX_BYTES:
        raise ValueError('Observation migration input limit must be at most 32 MiB')


def _candidate(db, label):
    identifier(label)
    row = db.execute('''SELECT system_identifier::text AS cluster,current_database() AS database,
        (SELECT oid::text FROM pg_database WHERE datname=current_database()) AS database_oid,
        current_schema() AS schema,(SELECT oid::text FROM pg_namespace WHERE nspname=current_schema()) AS schema_oid
        FROM pg_control_system()''').fetchone()
    return encode({'label': label, **dict(row)})


def _context(db, migration_id, candidate, source, policy_id, cursor):
    identifier(migration_id); identifier(source)
    if type(cursor) is not int or cursor < 0:
        raise ValueError('An exact nonnegative migration cursor is required')
    if policy_id != storage_policy()[0]:
        raise ValueError('Unsupported observation migration policy')
    row = db.execute('SELECT * FROM observation_storage_migrations WHERE id=?', (migration_id,)).fetchone()
    if row is None:
        raise ValueError('Observation storage migration does not exist')
    if (row['candidate_identity'], row['source_identity'], row['policy_id'], row['cursor']) != (
            _candidate(db, candidate), source, policy_id, cursor):
        raise ValueError('Observation migration candidate/source/policy/cursor mismatch')
    return dict(row)


def create_plan(repo, candidate, source, row_limit=MAX_ROWS, byte_limit=MAX_BYTES):
    """Freeze the candidate, external source receipt, policy and current indexed ID ceiling."""
    _limits(row_limit, byte_limit); identifier(source)
    migration_id = 'observation-storage-' + uuid.uuid4().hex
    with repo.connection() as db:
        db.execute("SET LOCAL statement_timeout='5s'")
        identity = _candidate(db, candidate)
        ceiling = db.execute('SELECT COALESCE(max(id),0) FROM source_observations').fetchone()[0]
        db.execute('''INSERT INTO observation_storage_migrations
            (id,candidate_identity,source_identity,policy_id,ceiling,row_limit,byte_limit) VALUES(?,?,?,?,?,?,?)''',
            (migration_id, identity, source, storage_policy()[0], ceiling, row_limit, byte_limit))
    return {'migration_id': migration_id, 'cursor': 0, 'ceiling': ceiling, 'policy_id': storage_policy()[0],
            'candidate_identity': json.loads(identity), 'source_identity': source,
            'row_limit': row_limit, 'byte_limit': byte_limit}


def _metadata(db, cursor, ceiling, limit):
    return [dict(row) for row in db.execute('''SELECT o.id,o.run_id,r.source_id,r.checked_at,r.status,
        o.payload_storage_version,o.payload_storage_generation,o.payload_snapshot_id,
        o.payload_storage_policy_id,o.original_payload_sha256,o.payload_projection_sha256,
        octet_length(o.payload) AS physical_bytes,
        CASE WHEN o.payload_storage_version=1 THEN octet_length(o.payload) ELSE s.original_bytes END AS input_bytes
        FROM source_observations o JOIN source_runs r ON r.id=o.run_id
        LEFT JOIN observation_snapshots s ON s.snapshot_id=o.payload_snapshot_id
        WHERE o.id>? AND o.id<=? ORDER BY o.id LIMIT ?''', (cursor, ceiling, limit))]


def _assess(db, row, budget):
    receipt = {'identity': row, 'owner': 'engineering', 'code': None, 'reason': None}
    if not isinstance(row['source_id'], str) or not 1 <= len(row['source_id']) <= 240:
        receipt.update(code='storage_unsupported_input', reason='Source identity exceeds the verified loader contract')
        return ('unresolved', receipt, None), 0
    if row['input_bytes'] is None or row['input_bytes'] > budget or row['physical_bytes'] > MAX_BYTES:
        receipt.update(code='storage_budget_exceeded', reason='Missing size identity or record exceeds the bounded input limit')
        return ('unresolved', receipt, None), 0
    try:
        loaded = load_observation(db, row['id'], row['source_id'])
        token = loaded.token
        if (token.run_id, token.source_id, token.checked_at, token.source_status, token.binding) != (
                row['run_id'], row['source_id'], row['checked_at'], row['status'],
                tuple(row[name] for name in ('payload_storage_version', 'payload_storage_generation',
                    'payload_storage_policy_id', 'original_payload_sha256', 'payload_projection_sha256', 'payload_snapshot_id'))):
            raise StorageContention('Observation changed during planning; prepare a fresh bounded turn')
        if len(loaded.raw) > budget:
            raise StorageCodecError('storage_budget_exceeded', 'Input changed beyond the reserved byte budget')
        prepared = prepare_observation(loaded.raw)
    except StorageCodecError as exc:
        receipt.update(code=exc.code, reason=str(exc))
        return ('unresolved', receipt, None), row['input_bytes']
    receipt.update(original_sha256=loaded.token.original_sha256, original_bytes=len(loaded.raw))
    if isinstance(prepared, UnresolvedObservation):
        receipt.update(code=prepared.code, reason=prepared.reason)
        return ('unresolved', receipt, loaded.token), len(loaded.raw)
    receipt.update(snapshot_id=prepared.snapshot_id, slots=len(prepared.slots))
    outcome = 'already_normalized' if row['payload_storage_version'] == 2 else (
        'would_normalize' if prepared.storage_version == 2 else 'inline_small')
    return (outcome, receipt, loaded.token), len(loaded.raw)


def prepare_turn(repo, migration_id, candidate, source, policy_id, cursor, seconds=MAX_SECONDS):
    """Inspect only the next bounded keyset page and prepare receipts outside write locks."""
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= MAX_SECONDS:
        raise ValueError('Observation planning time limit must be at most 120 seconds')
    deadline = time.monotonic() + seconds
    items, used, after = [], 0, cursor
    with repo.connection() as db:
        db.execute('SET TRANSACTION READ ONLY')
        db.execute("SET LOCAL statement_timeout='5s'")
        context = _context(db, migration_id, candidate, source, policy_id, cursor)
        rows = _metadata(db, cursor, context['ceiling'], context['row_limit'])
        for row in rows:
            if time.monotonic() >= deadline:
                break
            size = row['input_bytes']
            if size is not None and size <= context['byte_limit'] and used + size > context['byte_limit']:
                break
            item, consumed = _assess(db, row, context['byte_limit'] - used)
            items.append(item); used += consumed; after = row['id']
    return PlanningTurn(context, tuple(items), after, used, _SEAL)


def commit_turn(repo, turn):
    """Atomically checkpoint prepared planning receipts and pins after verifying their original identities."""
    if not isinstance(turn, PlanningTurn) or turn.seal is not _SEAL:
        raise ValueError('A verified observation planning turn is required')
    context = turn.migration
    with repo.connection() as db:
        db.execute("SET LOCAL statement_timeout='5s'")
        db.execute("SET LOCAL lock_timeout='100ms'")
        key = int(uuid.UUID(context['id'].removeprefix('observation-storage-'))) % (2**63)
        if not db.execute('SELECT pg_try_advisory_xact_lock(?)', (key,)).fetchone()[0]:
            raise StorageContention('Observation planner is busy; retry this turn within the existing budget')
        current = db.execute('SELECT * FROM observation_storage_migrations WHERE id=? FOR UPDATE NOWAIT', (context['id'],)).fetchone()
        if current is None or dict(current) != context:
            raise ValueError('Observation planning checkpoint changed; prepare a fresh bounded turn')
        if _candidate(db, json.loads(context['candidate_identity'])['label']) != context['candidate_identity']:
            raise ValueError('Observation planning candidate database changed')
        for outcome, receipt, token in turn.items:
            row = receipt['identity']
            if token is not None:
                recheck_observation(db, token)
            elif _metadata(db, row['id'] - 1, row['id'], 1) != [row]:
                raise ValueError('Unresolved observation identity changed; prepare a fresh bounded turn')
            db.execute('''INSERT INTO observation_storage_migration_items(migration_id,observation_id,outcome,receipt)
                VALUES(?,?,?,?)''', (context['id'], row['id'], outcome, encode(receipt)))
            if outcome == 'already_normalized':
                db.execute('''INSERT INTO observation_storage_pins(snapshot_id,owner_kind,owner_id)
                    VALUES(?,'migration',?) ON CONFLICT DO NOTHING''', (row['payload_snapshot_id'], context['id']))
        db.execute('''UPDATE observation_storage_migrations SET cursor=?,revision=revision+1,updated_at=clock_timestamp()
            WHERE id=?''', (turn.cursor, context['id']))
    return {'cursor': turn.cursor, 'scanned': len(turn.items), 'input_bytes': turn.input_bytes,
            'outcomes': [{'id': receipt['identity']['id'], 'outcome': outcome,
                          'code': receipt['code'], 'reason': receipt['reason']} for outcome, receipt, _ in turn.items]}


def migration_status(repo, migration_id, candidate, source, policy_id, cursor=None, issues_after=0):
    """Report exact remaining keyset work and a bounded page of engineering-owned unresolved IDs."""
    if type(issues_after) is not int or issues_after < 0:
        raise ValueError('Invalid unresolved observation cursor')
    with repo.connection() as db:
        db.execute('SET TRANSACTION READ ONLY')
        db.execute("SET LOCAL statement_timeout='5s'")
        if cursor is None:
            identifier(migration_id)
            checkpoint = db.execute('SELECT cursor FROM observation_storage_migrations WHERE id=?', (migration_id,)).fetchone()
            if checkpoint is None:
                raise ValueError('Observation storage migration does not exist')
            cursor = checkpoint['cursor']
        row = _context(db, migration_id, candidate, source, policy_id, cursor)
        remaining = db.execute('SELECT count(*) FROM source_observations WHERE id>? AND id<=?',
                               (cursor, row['ceiling'])).fetchone()[0]
        counts = {r['outcome']: r['count'] for r in db.execute('''SELECT outcome,count(*) AS count
            FROM observation_storage_migration_items WHERE migration_id=? GROUP BY outcome''', (migration_id,))}
        issues = [dict(r) for r in db.execute('''SELECT observation_id,receipt FROM observation_storage_migration_items
            WHERE migration_id=? AND outcome='unresolved' AND observation_id>? ORDER BY observation_id LIMIT 100''',
            (migration_id, issues_after))]
    return {'migration_id': migration_id, 'cursor': cursor, 'ceiling': row['ceiling'], 'remaining': remaining,
            'planning_complete': remaining == 0, 'migration_complete': False, 'counts': counts,
            'policy_id': policy_id, 'candidate_identity': json.loads(row['candidate_identity']),
            'source_identity': source, 'revision': row['revision'],
            'row_limit': row['row_limit'], 'byte_limit': row['byte_limit'],
            'unresolved': [{'id': r['observation_id'], **json.loads(r['receipt'])} for r in issues]}
