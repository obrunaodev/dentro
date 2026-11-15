"""Coalesce provably identical source-write operations inside their caller transaction."""
import hashlib
import json

from .job_queue import verify_lease
from .observation_storage import StorageContention


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _scope(db, source, purpose, job, request, suboperation=None):
    if not isinstance(source, str) or not source or not isinstance(purpose, str) or not purpose:
        raise ValueError('Invalid observation operation source or purpose')
    if job is not None:
        verify_lease(db, job)
    if request is not None:
        if not isinstance(request, dict) or not request:
            raise ValueError('Invalid stable observation request')
        owner = {'request': _digest(request)}
    elif job is not None:
        row = db.execute('SELECT observation_operation_epoch,payload,kind FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
        if row['observation_operation_epoch'] is None:
            return None  # No proven enqueue cycle on old jobs; retain their separate audit rows.
        owner = {'job': job['id'], 'epoch': row['observation_operation_epoch'],
                 'kind': row['kind'], 'payload': _digest(json.loads(row['payload']))}
    else:
        return None
    if suboperation is not None:
        if not isinstance(suboperation, dict) or not suboperation:
            raise ValueError('Invalid observation suboperation')
        owner['suboperation'] = _digest(suboperation)
    return {'source': source, 'purpose': purpose, 'owner': owner}


def input_identity(value):
    """Hash retained input content outside locks without copying its body into an operation receipt."""
    if not isinstance(value, (dict, list)):
        raise ValueError('Observation operation input must be an object or list')
    return _digest(value)


def begin_write(db, source, purpose, context, inputs, job=None, request=None, suboperation=None):
    """Lock an exact operation and resolve its committed run without using a rotating lease as identity."""
    if not isinstance(context, dict) or not isinstance(inputs, list):
        raise ValueError('Invalid observation operation context or inputs')
    scope = _scope(db, source, purpose, job, request, suboperation)
    if scope is None:
        return None
    descriptor = {**scope, 'context': _digest(context), 'inputs': _digest(inputs)}
    text = json.dumps(descriptor, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    key = _digest(descriptor)
    lock = int.from_bytes(bytes.fromhex(key[:16]), 'big', signed=True)
    if not db.execute('SELECT pg_try_advisory_xact_lock(?)', (lock,)).fetchone()[0]:
        raise StorageContention('Observation operation is busy; retry within the existing budget')
    old = db.execute('SELECT descriptor,run_id FROM observation_write_receipts WHERE operation_id=?', (key,)).fetchone()
    if old is not None and old['descriptor'] != text:
        raise ValueError('Observation operation receipt identity mismatch')
    return {'operation_id': key, 'scope_key': _digest(scope), 'source': source, 'purpose': purpose,
            'descriptor': text, 'run_id': old['run_id'] if old is not None else None}


def complete_write(db, operation, run_id):
    """Commit the run receipt with observations, references, checkpoint and outbox in the caller transaction."""
    if type(run_id) is not int or run_id < 1 or operation is not None and not isinstance(operation, dict):
        raise ValueError('Invalid observation write completion')
    if operation is None or operation['run_id'] is not None:
        return
    db.execute('''INSERT INTO observation_write_receipts(operation_id,scope_key,source_id,purpose,descriptor,run_id)
        VALUES(?,?,?,?,?,?)''', (operation['operation_id'], operation['scope_key'], operation['source'],
                               operation['purpose'], operation['descriptor'], run_id))


def resume_source_write(repo, source, purpose, job, suboperation=None):
    """Resume one committed job-cycle result before fetching an already advanced checkpoint again."""
    if job is None:
        return None
    with repo.connection() as db:
        scope = _scope(db, source, purpose, job, None, suboperation)
        if scope is None:
            return None
        rows = db.execute('''SELECT r.id,r.source_id,r.status,r.checked_at,r.result FROM observation_write_receipts o
            JOIN source_runs r ON r.id=o.run_id WHERE o.scope_key=? AND r.status IN ('success','partial') LIMIT 2''',
            (_digest(scope),)).fetchall()
        if len(rows) != 1:
            return None  # Multi-turn callers require exact context; never choose an arbitrary run.
        row = dict(rows[0])
    repo._materialize_source_run(row['id'], job)
    return {**json.loads(row['result']), 'source': row['source_id'], 'status': row['status'],
            'checked_at': row['checked_at'], 'observations': repo.source_observations(row['id'])}
