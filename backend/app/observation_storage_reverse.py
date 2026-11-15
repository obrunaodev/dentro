"""Reverse only unchanged pinned storage bindings while retaining newer application data."""
from dataclasses import dataclass, field
import hashlib
import json
import math
import time

from .ingestion_storage import encode, identifier
from .observation_content import StorageCodecError, UnresolvedObservation
from .observation_storage import (
    StorageContention, _BINDING_COLUMNS, _CONTROL_KEY, _read_control, _try_lock, load_observation,
    prepare_storage, recheck_observation, restore_inline_observation,
)
from .observation_storage_conversion import _migration
from .observation_storage_migration import MAX_BYTES, MAX_SECONDS, _candidate, _metadata

READER_CAPABILITY = 'observation-storage-v1'
_SEAL = object()


@dataclass(frozen=True)
class ReverseTurn:
    """Carry bounded reconstructed bytes and the exact pinned binding through rollback commit."""
    migration: dict
    checkpoint: dict
    control: tuple
    items: tuple
    cursor: int
    input_bytes: int
    key: str
    seal: object = field(repr=False)


class _ReverseFailure(Exception):
    def __init__(self, item, error):
        self.item, self.error = item, error
        super().__init__(str(error))


def _capability(db, capability):
    row = _read_control(db)
    if capability != row['required_capability']:
        referenced = db.execute('SELECT EXISTS(SELECT 1 FROM source_observations WHERE payload_snapshot_id IS NOT NULL)').fetchone()[0]
        reason = 'Referenced observations remain' if referenced else 'Independent rollback qualification is still required'
        raise ValueError(reason + '; a pre-storage binary is not an authorized rollback target')


def require_rollback_capability(repo, capability):
    """Reject an incompatible rollback binary; a capable label alone does not qualify its deployed process."""
    if not isinstance(capability, str) or not capability:
        raise ValueError('An explicit rollback reader capability is required')
    with repo.connection() as db:
        db.execute('SET TRANSACTION READ ONLY')
        db.execute("SET LOCAL statement_timeout='5s'")
        _capability(db, capability)
    return {'required_capability': READER_CAPABILITY, 'pre_storage_binary_allowed': False}


def _mode(db):
    row = _read_control(db)
    if row['mode'] != 'rollback_compatible':
        raise ValueError('Reverse conversion requires rollback-compatible mode')
    return row['mode'], row['revision'], row['write_policy_id']


def start_reverse(repo, migration_id, candidate, source, policy, expected_control_revision, actor,
                  receipt, max_attempts=3, reader_capability=READER_CAPABILITY):
    """Explicitly pause referenced writes and start a bounded rollback without removing any pin or content."""
    identifier(actor)
    if type(expected_control_revision) is not int or expected_control_revision < 0:
        raise ValueError('An exact storage control revision is required')
    if type(max_attempts) is not int or not 1 <= max_attempts <= 3 or not isinstance(receipt, dict) or not receipt:
        raise ValueError('Rollback requires a nonempty maintenance receipt and at most three race attempts')
    encoded = encode(receipt)
    # The global mode switch and the scoped checkpoint must commit together.
    with repo.connection() as db:
        db.execute("SET LOCAL statement_timeout='5s'")
        db.execute("SET LOCAL lock_timeout='100ms'")
        _migration(db, migration_id, candidate, source, policy)
        _try_lock(db, _CONTROL_KEY)
        _capability(db, reader_capability)
        control = _read_control(db)
        if control['revision'] != expected_control_revision or control['mode'] not in ('mixed','normalized_required','rollback_compatible'):
            raise ValueError('Storage control changed or cannot enter rollback; recover its current revision first')
        forward = db.execute('SELECT revision FROM observation_storage_conversions WHERE migration_id=? FOR SHARE NOWAIT', (migration_id,)).fetchone()
        if forward is None:
            raise ValueError('A retained conversion checkpoint is required')
        if control['mode'] != 'rollback_compatible':
            db.execute('''UPDATE observation_storage_control SET mode='rollback_compatible',revision=revision+1,
                actor=?,receipt=?,updated_at=clock_timestamp() WHERE id=1''', (actor, encoded))
        db.execute('''INSERT INTO observation_storage_reversals(migration_id,max_attempts,conversion_revision)
            VALUES(?,?,?) ON CONFLICT DO NOTHING''', (migration_id, max_attempts, forward['revision']))
        state = db.execute('SELECT * FROM observation_storage_reversals WHERE migration_id=?', (migration_id,)).fetchone()
        if state['max_attempts'] != max_attempts or state['conversion_revision'] != forward['revision']:
            raise ValueError('Rollback attempts or conversion scope cannot be reset')
        revision = _read_control(db)['revision']
    return {'migration_id': migration_id, 'cursor': state['cursor'], 'control_revision': revision, 'max_attempts': max_attempts}


def _target_matches(row, target):
    if target is None or target['outcome'] not in ('converted','already_converted'):
        return False
    original = json.loads(target['receipt'])
    identity = original['identity']
    return (row['run_id'],row['source_id'],row['checked_at'],row['status'],row['payload_storage_generation'],
            row['payload_snapshot_id'],row['original_payload_sha256']) == (
            identity['run_id'],identity['source_id'],identity['checked_at'],identity['status'],
            original['storage_generation'],original['snapshot_id'],original['original_sha256'])


def _prepare_row(db, row, target, previous, budget, migration_id):
    receipt = {'identity': row, 'owner': 'engineering', 'code': None, 'reason': None}
    item = {'receipt': receipt, 'token': None, 'prepared': None, 'attempt': 1, 'existing': False}
    if previous is not None:
        item['attempt'] = previous['attempt'] + 1
        if previous['outcome'] != 'raced':
            return {**item, 'outcome': previous['outcome'], 'receipt': json.loads(previous['receipt']), 'existing': True}, 0
    if row['payload_storage_version'] == 2 and not _target_matches(row, target):
        receipt.update(code='storage_changed', reason='Newer or unowned binding/origin is preserved; it is outside the converted rollback witness')
        return {**item, 'outcome': 'unresolved'}, 0
    if row['input_bytes'] is None or row['input_bytes'] > budget or row['physical_bytes'] > MAX_BYTES:
        receipt.update(code='storage_budget_exceeded', reason='Rollback input exceeds the frozen reconstruction budget')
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
            raise StorageContention('Rollback parent or binding changed during preparation')
        item['token'] = loaded.token
        if len(loaded.raw) > budget:
            raise StorageContention('Rollback input grew beyond the reserved budget')
        receipt.update(original_sha256=loaded.token.original_sha256, original_bytes=len(loaded.raw))
        if row['payload_storage_version'] == 1:
            return {**item, 'outcome': 'unchanged_inline'}, len(loaded.raw)
        pin = db.execute('''SELECT 1 FROM observation_storage_pins WHERE snapshot_id=?
            AND owner_kind='migration' AND owner_id=?''', (row['payload_snapshot_id'], migration_id)).fetchone()
        if pin is None:
            raise StorageCodecError('storage_unavailable', 'The converted snapshot is not pinned for this rollback')
        prepared = prepare_storage(loaded.raw)
    except StorageCodecError as exc:
        receipt.update(code=exc.code, reason=str(exc))
        return {**item, 'outcome': 'unresolved'}, row['input_bytes']
    if isinstance(prepared, UnresolvedObservation):
        receipt.update(code=prepared.code, reason=prepared.reason)
        return {**item, 'outcome': 'unresolved'}, len(loaded.raw)
    return {**item, 'outcome': 'restored', 'prepared': prepared}, len(loaded.raw)


def prepare_reverse(repo, migration_id, candidate, source, policy, cursor, seconds=MAX_SECONDS):
    """Reconstruct one bounded pinned batch outside locks without adopting newer observation content."""
    if type(cursor) is not int or cursor < 0 or type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0 < seconds <= MAX_SECONDS:
        raise ValueError('Rollback requires an exact cursor and at most 120 seconds')
    deadline = time.monotonic() + seconds
    items, used, after = [], 0, cursor
    with repo.connection() as db:
        db.execute('SET TRANSACTION READ ONLY')
        db.execute("SET LOCAL statement_timeout='5s'")
        migration = _migration(db, migration_id, candidate, source, policy)
        control = _mode(db)
        state = db.execute('SELECT * FROM observation_storage_reversals WHERE migration_id=?', (migration_id,)).fetchone()
        if state is None or state['cursor'] != cursor:
            raise ValueError('Rollback cursor mismatch; recover it with reverse-status')
        rows = _metadata(db, cursor, migration['ceiling'], migration['row_limit'])
        upper = rows[-1]['id'] if rows else cursor
        histories = []
        for table in ('observation_storage_conversion_items','observation_storage_reverse_items'):
            histories.append({r['observation_id']: dict(r) for r in db.execute('''SELECT DISTINCT ON (observation_id) * FROM '''+table+'''
                WHERE migration_id=? AND observation_id>? AND observation_id<=? ORDER BY observation_id,attempt DESC LIMIT 100''', (migration_id,cursor,upper))})
        for row in rows:
            if time.monotonic() >= deadline:
                break
            size = row['input_bytes']
            if size is not None and size <= migration['byte_limit'] and used + size > migration['byte_limit']:
                break
            item, consumed = _prepare_row(db,row,histories[0].get(row['id']),histories[1].get(row['id']),migration['byte_limit']-used,migration_id)
            items.append(item)
            used += consumed
            after = row['id']
    key = hashlib.sha256(encode({'migration':migration_id,'direction':'reverse','revision':state['revision'],
        'cursor':cursor,'control':control,'items':[{'receipt':i['receipt'],'attempt':i['attempt']} for i in items]}).encode()).hexdigest()
    return ReverseTurn(migration,dict(state),control,tuple(items),after,used,key,_SEAL)


def _lock_turn(db, turn):
    db.execute("SET LOCAL statement_timeout='5s'")
    db.execute("SET LOCAL lock_timeout='100ms'")
    _try_lock(db,int(turn.key[:16],16)-2**63)
    state = db.execute('SELECT * FROM observation_storage_reversals WHERE migration_id=? FOR UPDATE NOWAIT', (turn.migration['id'],)).fetchone()
    identity = turn.migration['candidate_identity']
    if _candidate(db,json.loads(identity)['label']) != identity:
        raise ValueError('Rollback candidate database changed')
    old = db.execute('SELECT result FROM observation_storage_reverse_turns WHERE turn_key=?', (turn.key,)).fetchone()
    if old is not None:
        return json.loads(old['result'])
    if state is None or dict(state) != turn.checkpoint:
        raise ValueError('Rollback checkpoint changed; prepare a fresh turn')
    _try_lock(db,_CONTROL_KEY,shared=True)
    if _mode(db) != turn.control:
        raise StorageContention('Rollback mode/policy revision changed; prepare a fresh turn')
    return None


def _record(db, turn, item, outcome, receipt):
    db.execute('''INSERT INTO observation_storage_reverse_items(migration_id,observation_id,attempt,outcome,receipt)
        VALUES(?,?,?,?,?)''', (turn.migration['id'],item['receipt']['identity']['id'],item['attempt'],outcome,encode(receipt)))


def _restore(db, turn, item):
    receipt, token = item['receipt'], item['token']
    row = receipt['identity']
    try:
        if item['existing']:
            return item['outcome'], receipt
        if token is not None:
            recheck_observation(db,token)
        elif _metadata(db,row['id']-1,row['id'],1) != [row]:
            raise StorageCodecError('storage_changed','Unresolved rollback input changed after preparation')
        if item['prepared'] is not None:
            stored = restore_inline_observation(db,item['prepared'],token,turn.migration['id'])
            receipt = {**receipt,'storage_generation':stored.storage_generation,'snapshot_id':token.binding[5]}
        _record(db,turn,item,item['outcome'],receipt)
        return item['outcome'], receipt
    except StorageCodecError as exc:
        raise _ReverseFailure(item,exc) from exc


def _summary(outcome, receipt):
    return {'id':receipt['identity']['id'],'outcome':outcome,'code':receipt['code'],'reason':receipt['reason']}


def _finish(db, turn, outcomes, cursor):
    result = {'cursor':cursor,'scanned':len(outcomes),'input_bytes':turn.input_bytes,'outcomes':outcomes}
    db.execute('''UPDATE observation_storage_reversals SET cursor=?,revision=revision+1,updated_at=clock_timestamp()
        WHERE migration_id=?''', (cursor,turn.migration['id']))
    db.execute('''INSERT INTO observation_storage_reverse_turns(turn_key,migration_id,expected_revision,result)
        VALUES(?,?,?,?)''', (turn.key,turn.migration['id'],turn.checkpoint['revision'],encode(result)))
    return result


def commit_reverse(repo, turn):
    """Restore a complete batch atomically or journal a failed row only after the entire batch rolls back."""
    if not isinstance(turn,ReverseTurn) or turn.seal is not _SEAL:
        raise ValueError('A verified reverse turn is required')
    try:
        with repo.connection() as db:
            old = _lock_turn(db,turn)
            if old is not None:
                return old
            return _finish(db,turn,[_summary(*_restore(db,turn,i)) for i in turn.items],turn.cursor)
    except _ReverseFailure as failure:
        with repo.connection() as db:
            old = _lock_turn(db,turn)
            if old is not None:
                return old
            item,error = failure.item,failure.error
            outcome = 'raced' if error.code=='storage_changed' and item['attempt']<turn.checkpoint['max_attempts'] else 'unresolved'
            receipt = {**item['receipt'],'code':error.code,'reason':str(error),'retry_exhausted':error.code=='storage_changed' and outcome=='unresolved'}
            _record(db,turn,item,outcome,receipt)
            return _finish(db,turn,[_summary(outcome,receipt)],turn.checkpoint['cursor'])


def reverse_status(repo, migration_id, candidate, source, policy, cursor=None, issues_after=0):
    """Report scoped rollback progress while keeping old-binary and whole-copy qualification blocked."""
    if cursor is not None and (type(cursor) is not int or cursor<0) or type(issues_after) is not int or issues_after<0:
        raise ValueError('Invalid rollback status cursor')
    with repo.connection() as db:
        db.execute('SET TRANSACTION READ ONLY')
        db.execute("SET LOCAL statement_timeout='5s'")
        migration = _migration(db,migration_id,candidate,source,policy)
        state = db.execute('SELECT * FROM observation_storage_reversals WHERE migration_id=?', (migration_id,)).fetchone()
        if state is None or cursor is not None and state['cursor']!=cursor:
            raise ValueError('Rollback checkpoint does not match')
        remaining = db.execute('SELECT count(*) FROM source_observations WHERE id>? AND id<=?', (state['cursor'],migration['ceiling'])).fetchone()[0]
        latest = '''SELECT DISTINCT ON (observation_id) observation_id,outcome,receipt FROM observation_storage_reverse_items
            WHERE migration_id=? ORDER BY observation_id,attempt DESC'''
        counts = {r['outcome']:r['count'] for r in db.execute('SELECT outcome,count(*) AS count FROM ('+latest+') t GROUP BY outcome',(migration_id,))}
        issues = [dict(r) for r in db.execute('SELECT * FROM ('+latest+") t WHERE outcome IN ('raced','unresolved') AND observation_id>? ORDER BY observation_id LIMIT 100",(migration_id,issues_after))]
        referenced = db.execute('SELECT count(*) FROM source_observations WHERE payload_snapshot_id IS NOT NULL').fetchone()[0]
    return {'migration_id':migration_id,'cursor':state['cursor'],'revision':state['revision'],'remaining':remaining,'counts':counts,
        'reverse_complete':remaining==0 and not counts.get('raced') and not counts.get('unresolved'),
        'global_referenced_rows':referenced,'pre_storage_binary_allowed':False,'migration_complete':False,
        'issues':[{'id':r['observation_id'],'outcome':r['outcome'],**json.loads(r['receipt'])} for r in issues]}
