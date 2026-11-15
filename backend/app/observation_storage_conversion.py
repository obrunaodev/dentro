"""Losslessly convert bounded historical observations without publishing new semantic evidence."""
from dataclasses import dataclass, field
import hashlib
import json
import math
import time

from .ingestion_storage import encode, identifier
from .observation_content import StorageCodecError, UnresolvedObservation
from .observation_storage import (
    StorageContention, _BINDING_COLUMNS, _CONTROL_KEY, _read_control, _try_lock, load_observation,
    prepare_storage, recheck_observation, store_observation,
)
from .observation_storage_migration import MAX_BYTES, MAX_SECONDS, _candidate, _context, _metadata

_SEAL = object()


@dataclass(frozen=True)
class ConversionTurn:
    """Retain bounded prepared input, exact storage tokens and a stable turn identity."""
    migration: dict
    checkpoint: dict
    control: tuple
    items: tuple
    cursor: int
    input_bytes: int
    key: str
    seal: object = field(repr=False)


class _RowFailure(Exception):
    def __init__(self, item, error):
        self.item, self.error = item, error
        super().__init__(str(error))


def _mode(db, policy):
    row = _read_control(db)
    if row['mode'] not in ('mixed', 'normalized_required') or row['write_policy_id'] != policy:
        raise ValueError('Conversion requires the qualified mixed/normalized-required mode and exact write policy')
    return row['mode'], row['revision'], row['write_policy_id']


def _migration(db, migration_id, candidate, source, policy):
    identifier(migration_id)
    row = db.execute('SELECT cursor FROM observation_storage_migrations WHERE id=?', (migration_id,)).fetchone()
    if row is None:
        raise ValueError('Observation storage plan does not exist')
    return _context(db, migration_id, candidate, source, policy, row['cursor'])


def start_conversion(repo, migration_id, candidate, source, policy, max_attempts=3):
    """Create an independent conversion cursor without enabling modes or resetting any retry budget."""
    if type(max_attempts) is not int or not 1 <= max_attempts <= 3:
        raise ValueError('Conversion attempts must be between 1 and 3')
    with repo.connection() as db:
        db.execute("SET LOCAL statement_timeout='5s'")
        _migration(db, migration_id, candidate, source, policy)
        _try_lock(db, _CONTROL_KEY, shared=True); _mode(db, policy)
        db.execute('''INSERT INTO observation_storage_conversions(migration_id,max_attempts)
            VALUES(?,?) ON CONFLICT DO NOTHING''', (migration_id, max_attempts))
        row = db.execute('SELECT * FROM observation_storage_conversions WHERE migration_id=?', (migration_id,)).fetchone()
        if row['max_attempts'] != max_attempts:
            raise ValueError('Existing conversion retry budget differs; it cannot be reset')
    return dict(row)


def _prepare_row(db, row, budget, history):
    receipt = {'identity': row, 'code': None, 'reason': None, 'owner': 'engineering'}
    item = {'receipt': receipt, 'token': None, 'prepared': None, 'attempt': 1, 'existing': False}
    if history is not None:
        item['attempt'] = history['attempt'] + 1
        if history['outcome'] != 'raced':
            return {**item, 'outcome': history['outcome'], 'existing': True,
                    'receipt': json.loads(history['receipt'])}, 0
    if row['input_bytes'] is None or row['input_bytes'] > budget or row['physical_bytes'] > MAX_BYTES:
        receipt.update(code='storage_budget_exceeded', reason='Record cannot be loaded within this frozen input budget')
        return {**item, 'outcome': 'unresolved'}, 0
    if not isinstance(row['source_id'], str) or not 1 <= len(row['source_id']) <= 240:
        receipt.update(code='storage_unsupported_input', reason='Source identity exceeds the verified loader contract')
        return {**item, 'outcome': 'unresolved'}, 0
    try:
        loaded = load_observation(db, row['id'], row['source_id'])
        token = loaded.token
        if (token.run_id, token.source_id, token.checked_at, token.source_status, token.binding) != (
                row['run_id'], row['source_id'], row['checked_at'], row['status'],
                tuple(row[name] for name in _BINDING_COLUMNS)):
            raise StorageContention('Observation parent or binding changed during preparation')
        if len(loaded.raw) > budget:
            raise StorageContention('Observation grew beyond the reserved input; prepare a fresh bounded turn')
        item['token'] = loaded.token
        prepared = prepare_storage(loaded.raw)
    except StorageCodecError as exc:
        receipt.update(code=exc.code, reason=str(exc))
        return {**item, 'outcome': 'unresolved'}, row['input_bytes']
    receipt.update(original_sha256=loaded.token.original_sha256, original_bytes=len(loaded.raw))
    if isinstance(prepared, UnresolvedObservation):
        receipt.update(code=prepared.code, reason=prepared.reason)
        return {**item, 'outcome': 'unresolved'}, len(loaded.raw)
    outcome = 'already_converted' if loaded.token.binding[0] == 2 else (
        'converted' if prepared.content.storage_version == 2 else 'unchanged_small')
    return {**item, 'outcome': outcome, 'prepared': prepared}, len(loaded.raw)


def prepare_conversion(repo, migration_id, candidate, source, policy, cursor, seconds=MAX_SECONDS):
    """Prepare at most one frozen keyset batch without holding publication or conversion locks."""
    if type(cursor) is not int or cursor < 0 or type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= MAX_SECONDS:
        raise ValueError('Conversion requires an exact cursor and a time budget of at most 120 seconds')
    deadline = time.monotonic() + seconds
    items, used, after = [], 0, cursor
    with repo.connection() as db:
        db.execute('SET TRANSACTION READ ONLY'); db.execute("SET LOCAL statement_timeout='5s'")
        migration = _migration(db, migration_id, candidate, source, policy)
        control = _mode(db, policy)
        state = db.execute('SELECT * FROM observation_storage_conversions WHERE migration_id=?', (migration_id,)).fetchone()
        if state is None or state['cursor'] != cursor:
            raise ValueError('Conversion cursor mismatch; recover the committed cursor with conversion-status')
        rows = _metadata(db, cursor, migration['ceiling'], migration['row_limit'])
        history = {r['observation_id']: dict(r) for r in db.execute('''SELECT DISTINCT ON (observation_id) *
            FROM observation_storage_conversion_items WHERE migration_id=? AND observation_id>? AND observation_id<=?
            ORDER BY observation_id,attempt DESC LIMIT 100''', (migration_id, cursor, rows[-1]['id'] if rows else cursor))}
        for row in rows:
            if time.monotonic() >= deadline:
                break
            size = row['input_bytes']
            if size is not None and size <= migration['byte_limit'] and used + size > migration['byte_limit']:
                break
            item, size = _prepare_row(db, row, migration['byte_limit'] - used, history.get(row['id']))
            items.append(item); used += size; after = row['id']
    descriptor = {'migration': migration_id, 'revision': state['revision'], 'cursor': cursor, 'control': control,
                  'items': [{'receipt': item['receipt'], 'attempt': item['attempt']} for item in items]}
    key = hashlib.sha256(encode(descriptor).encode()).hexdigest()
    return ConversionTurn(migration, dict(state), control, tuple(items), after, used, key, _SEAL)


def _lock_turn(db, turn):
    db.execute("SET LOCAL statement_timeout='5s'"); db.execute("SET LOCAL lock_timeout='100ms'")
    _try_lock(db, int(turn.key[:16], 16) - 2**63)
    state = db.execute('SELECT * FROM observation_storage_conversions WHERE migration_id=? FOR UPDATE NOWAIT',
                       (turn.migration['id'],)).fetchone()
    identity = turn.migration['candidate_identity']
    if _candidate(db, json.loads(identity)['label']) != identity:
        raise ValueError('Conversion candidate database changed')
    previous = db.execute('SELECT result FROM observation_storage_conversion_turns WHERE turn_key=?', (turn.key,)).fetchone()
    if previous is not None:
        return json.loads(previous['result'])
    if state is None or dict(state) != turn.checkpoint:
        raise ValueError('Conversion checkpoint changed; prepare a fresh bounded turn')
    _try_lock(db, _CONTROL_KEY, shared=True)
    if _mode(db, turn.migration['policy_id']) != turn.control:
        raise StorageContention('Storage policy/mode changed; prepare a fresh bounded turn')
    return None


def _record_item(db, turn, item, outcome, receipt):
    db.execute('''INSERT INTO observation_storage_conversion_items(migration_id,observation_id,attempt,outcome,receipt)
        VALUES(?,?,?,?,?)''', (turn.migration['id'], item['receipt']['identity']['id'], item['attempt'], outcome, encode(receipt)))


def _convert_item(db, turn, item):
    receipt, token = item['receipt'], item['token']
    row = receipt['identity']
    try:
        if item['existing']:
            return item['outcome'], receipt
        if token is not None:
            recheck_observation(db, token)
        elif _metadata(db, row['id'] - 1, row['id'], 1) != [row]:
            raise StorageCodecError('storage_changed', 'Unresolved row changed after preparation')
        if item['prepared'] is not None:
            stored = store_observation(db, item['prepared'], row['run_id'], expected=token)
            receipt = {**receipt, 'storage_generation': stored.storage_generation,
                       'snapshot_id': item['prepared'].content.snapshot_id, 'storage_version': stored.storage_version}
            if stored.storage_version == 2:
                db.execute('''INSERT INTO observation_storage_pins(snapshot_id,owner_kind,owner_id)
                    VALUES(?,'migration',?) ON CONFLICT DO NOTHING''', (receipt['snapshot_id'], turn.migration['id']))
        _record_item(db, turn, item, item['outcome'], receipt)
        return item['outcome'], receipt
    except StorageCodecError as exc:
        raise _RowFailure(item, exc) from exc


def _finish(db, turn, outcomes, cursor):
    result = {'cursor': cursor, 'scanned': len(outcomes), 'input_bytes': turn.input_bytes, 'outcomes': outcomes}
    db.execute('''UPDATE observation_storage_conversions SET cursor=?,revision=revision+1,updated_at=clock_timestamp()
        WHERE migration_id=?''', (cursor, turn.migration['id']))
    db.execute('''INSERT INTO observation_storage_conversion_turns(turn_key,migration_id,expected_revision,result)
        VALUES(?,?,?,?)''', (turn.key, turn.migration['id'], turn.checkpoint['revision'], encode(result)))
    return result


def _summary(outcome, receipt):
    return {'id': receipt['identity']['id'], 'outcome': outcome, 'code': receipt['code'], 'reason': receipt['reason']}


def commit_conversion(repo, turn):
    """Commit lossless bindings, pins and receipts together, or retain a bounded failed-row attempt."""
    if not isinstance(turn, ConversionTurn) or turn.seal is not _SEAL:
        raise ValueError('A verified conversion turn is required')
    try:
        with repo.connection() as db:
            old = _lock_turn(db, turn)
            if old is not None:
                return old
            outcomes = [_summary(*_convert_item(db, turn, item)) for item in turn.items]
            return _finish(db, turn, outcomes, turn.cursor)
    except _RowFailure as failure:
        # The failed transaction is already rolled back; never journal failure
        # through a savepoint while retaining earlier row conversions or locks.
        with repo.connection() as db:
            old = _lock_turn(db, turn)
            if old is not None:
                return old
            item, error = failure.item, failure.error
            outcome = 'raced' if error.code == 'storage_changed' and item['attempt'] < turn.checkpoint['max_attempts'] else 'unresolved'
            receipt = {**item['receipt'], 'code': error.code, 'reason': str(error),
                       'retry_exhausted': error.code == 'storage_changed' and outcome == 'unresolved'}
            _record_item(db, turn, item, outcome, receipt)
            return _finish(db, turn, [_summary(outcome, receipt)], turn.checkpoint['cursor'])


def conversion_status(repo, migration_id, candidate, source, policy, cursor=None, issues_after=0):
    """Report conversion progress separately from planning and whole-copy release qualification."""
    if cursor is not None and (type(cursor) is not int or cursor < 0) or type(issues_after) is not int or issues_after < 0:
        raise ValueError('Invalid conversion status cursor')
    with repo.connection() as db:
        db.execute('SET TRANSACTION READ ONLY'); db.execute("SET LOCAL statement_timeout='5s'")
        migration = _migration(db, migration_id, candidate, source, policy)
        state = db.execute('SELECT * FROM observation_storage_conversions WHERE migration_id=?', (migration_id,)).fetchone()
        if state is None or cursor is not None and state['cursor'] != cursor:
            raise ValueError('Conversion does not exist or expected cursor differs')
        remaining = db.execute('SELECT count(*) FROM source_observations WHERE id>? AND id<=?',
                               (state['cursor'], migration['ceiling'])).fetchone()[0]
        latest = '''SELECT DISTINCT ON (observation_id) observation_id,outcome,receipt
            FROM observation_storage_conversion_items WHERE migration_id=? ORDER BY observation_id,attempt DESC'''
        counts = {r['outcome']: r['count'] for r in db.execute('SELECT outcome,count(*) AS count FROM ('+latest+') t GROUP BY outcome', (migration_id,))}
        issues = [dict(r) for r in db.execute('SELECT * FROM ('+latest+") t WHERE outcome IN ('unresolved','raced') AND observation_id>? ORDER BY observation_id LIMIT 100", (migration_id, issues_after))]
    return {'migration_id': migration_id, 'cursor': state['cursor'], 'ceiling': migration['ceiling'],
            'revision': state['revision'], 'max_attempts': state['max_attempts'], 'remaining': remaining, 'counts': counts,
            'conversion_complete': remaining == 0 and not counts.get('unresolved') and not counts.get('raced'),
            'migration_complete': False, 'issues': [{'id': r['observation_id'], 'outcome': r['outcome'],
                                                   **json.loads(r['receipt'])} for r in issues]}
