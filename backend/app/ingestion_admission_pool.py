"""Admit finite CPU turns fairly while retaining slots until physical exit is confirmed."""
import json
import time
import uuid
from contextlib import nullcontext

from .ingestion_routes import capture_routes, guard_routes
from .ingestion_storage import canonical_workspace, encode, identifier, identity, lock_admission_pool, locked_row, transaction
from .job_queue import verify_lease

STAGES = {'preview', 'native', 'layout', 'ocr', 'classification', 'inspection'}
SUBJECT_STATES = {'ready', 'waiting', 'finished', 'failed'}


def processing_policy(db):
    """Validate the persisted initial CPU limits rather than trusting environment defaults."""
    row = db.execute('SELECT revision,payload FROM ingestion_processing_policy WHERE id=1').fetchone()
    policy = json.loads(row['payload'])
    maxima = {'preview_pages': 1, 'preview_seconds': 30, 'native_pages': 8, 'layout_pages': 2,
              'batch_seconds': 120, 'termination_grace': 10, 'slots': 2}
    if (type(row['revision']) is not int or row['revision'] < 1 or set(policy) != set(maxima)
            or any(type(policy[key]) is not int or not 1 <= policy[key] <= maximum for key, maximum in maxima.items())):
        raise ValueError('Processing policy exceeds the validated CPU admission limits')
    return {'revision': row['revision'], **policy}


def ready_subject(repo, kind, reference_id, payload, source_id, wake_dependency=False):
    """Put changed work at the fair queue's back without reviving unchanged failed inputs."""
    identifier(reference_id)
    identifier(source_id)
    if kind not in ('workspace', 'gazette', 'inspection') or type(wake_dependency) is not bool:
        raise ValueError('Invalid CPU scheduling subject')
    encoded = encode(payload)
    with transaction(repo) as db:
        capture_routes(db, ['shared-resources', 'source:' + source_id], 'v2')
        lock_admission_pool(db)
        if kind == 'workspace':
            reference_id = canonical_workspace(db, reference_id)
        key = identity({'kind': kind, 'reference': reference_id})
        old = db.execute('SELECT * FROM ingestion_subjects WHERE id=?', (key,)).fetchone()
        if old is not None:
            changed = old['payload'] != encoded
            state = old['state']
            if state != 'running' and (changed or wake_dependency and state == 'waiting'):
                state = 'ready'
            order = _next_order(db) if state == 'ready' and old['state'] != 'ready' else old['ready_order']
            db.execute('UPDATE ingestion_subjects SET payload=?,state=?,ready_order=?,reason=? WHERE id=?',
                       (encoded, state, order, None if state == 'ready' else old['reason'], key))
        else:
            db.execute('INSERT INTO ingestion_subjects VALUES (?,?,?,\'ready\',?,?,NULL)',
                       (key, kind, reference_id, _next_order(db), encoded))
    return key


def admit_turn(repo, job, subject_id, stage, pinned_input, connection=None, max_seconds=None):
    """Reserve one of two slots only for the oldest ready subject and one shared input sponsor."""
    identifier(subject_id)
    if stage not in STAGES:
        raise ValueError('Invalid finite processing stage')
    encode(pinned_input)
    if 'subject_id' in job['payload'] and job['payload']['subject_id'] != subject_id:
        raise ValueError('CPU job belongs to another scheduling subject')
    input_key = identity({'stage': stage, 'input': pinned_input})
    now = int(time.time())
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        guard_routes(db, job['kind'], job['payload'])
        lock_admission_pool(db)
        policy = processing_policy(db)
        _validate_batch(stage, pinned_input, policy)
        maximum = policy['preview_seconds'] if stage in ('preview', 'inspection') else policy['batch_seconds']
        if max_seconds is not None and (type(max_seconds) is not int or max_seconds < 1):
            raise ValueError('CPU turn deadline must be a positive number of seconds')
        subject = locked_row(db, 'ingestion_subjects', 'id', subject_id)
        oldest = db.execute("SELECT id FROM ingestion_subjects WHERE state='ready' ORDER BY ready_order,id LIMIT 1").fetchone()
        active = db.execute("SELECT slot FROM processing_turns WHERE state IN ('running','stopping')").fetchall()
        occupied = {row['slot'] for row in active}
        reason = ('subject_not_ready' if subject['state'] != 'ready' else 'round_robin_wait'
                  if oldest is None or oldest['id'] != subject_id else 'cpu_capacity' if len(occupied) >= policy['slots'] else None)
        if reason is not None:
            return _yield_admission(db, job, reason)
        sponsor = db.execute("SELECT turn_id FROM ingestion_turn_inputs WHERE input_key=? AND state='active'", (input_key,)).fetchone()
        if sponsor is not None:
            db.execute("UPDATE ingestion_subjects SET state='waiting',reason=? WHERE id=?", ('shared_input:' + input_key, subject_id))
            return _yield_admission(db, job, 'waiting_shared_input')
        verify_lease(db, job)
        key, slot = uuid.uuid4().hex, next(number for number in range(policy['slots']) if number not in occupied)
        seconds = maximum if max_seconds is None else min(maximum, max_seconds)
        payload = {'stage': stage, 'input': pinned_input, 'policy': policy, 'subject_payload': json.loads(subject['payload'])}
        db.execute('INSERT INTO processing_turns VALUES (?,?,?,?,?,?,?,\'running\',?,NULL)',
                   (key, subject_id, slot, job['id'], job['lease_token'], now + min(15, seconds), now + seconds, encode(payload)))
        db.execute("INSERT INTO ingestion_turn_inputs VALUES (?,?,'active')", (key, input_key))
        db.execute("UPDATE ingestion_subjects SET state='running',ready_order=?,reason=NULL WHERE id=?", (_next_order(db), subject_id))
    return {'admitted': True, 'id': key, 'subject_id': subject_id, 'slot': slot, 'lease_token': job['lease_token'],
            'deadline': now + seconds, 'seconds': seconds, 'payload': payload}


def renew_turn(repo, job, turn_id):
    """Renew physical execution ownership only until its fixed stage deadline."""
    identifier(turn_id)
    now = int(time.time())
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        verify_lease(db, job)
        row = db.execute('SELECT * FROM processing_turns WHERE id=?', (turn_id,)).fetchone()
        if (row is None or row['job_id'] != job['id'] or row['lease_token'] != job['lease_token']
                or row['state'] != 'running' or row['lease_until'] <= now or row['deadline'] <= now):
            raise ValueError('CPU execution lease is expired or no longer owned')
        db.execute('UPDATE processing_turns SET lease_until=? WHERE id=?', (min(now + 15, row['deadline']), turn_id))


def wait_subject(repo, subject_id, expected_payload, reason):
    """Demote only unchanged idle readiness after a fenced preparation; never interrupt another turn."""
    identifier(subject_id)
    if not isinstance(reason, str) or not reason:
        raise ValueError('Waiting CPU subject requires an explicit reason')
    with transaction(repo) as db:
        lock_admission_pool(db)
        db.execute("UPDATE ingestion_subjects SET state='waiting',reason=? WHERE id=? AND state='ready' AND payload=?",
                   (reason, subject_id, encode(expected_payload)))


def finish_turn(repo, turn, disposition='ready', reason=None):
    """Release admission only after the independent supervisor has recorded physical exit."""
    if not isinstance(turn, dict) or disposition not in SUBJECT_STATES or reason is not None and not isinstance(reason, str):
        raise ValueError('Invalid CPU completion')
    with transaction(repo) as db:
        lock_admission_pool(db)
        row = db.execute('SELECT * FROM processing_turns WHERE id=?', (identifier(turn.get('id')),)).fetchone()
        if row is None or row['lease_token'] != turn.get('lease_token'):
            raise ValueError('Physical turn does not belong to this execution')
        if row['state'] in ('finished', 'failed'):
            return
        receipt = json.loads(row['process_receipt']) if row['process_receipt'] is not None else None
        if receipt is None or receipt.get('confirmed_exit') is not True:
            raise ValueError('Physical exit is unconfirmed; CPU slot must remain occupied')
        subject = locked_row(db, 'ingestion_subjects', 'id', row['subject_id'])
        if disposition != 'waiting' and json.loads(subject['payload']) != json.loads(row['payload'])['subject_payload']:
            disposition, reason = 'ready', None
        if subject['reason'] is not None and subject['reason'].startswith('identity_merged_into:'):
            disposition, reason = 'waiting', subject['reason']
        db.execute("UPDATE processing_turns SET state=? WHERE id=?", ('failed' if disposition == 'failed' else 'finished', row['id']))
        db.execute('UPDATE ingestion_subjects SET state=?,reason=? WHERE id=?', (disposition, reason, row['subject_id']))
        input_row = db.execute('SELECT input_key FROM ingestion_turn_inputs WHERE turn_id=?', (row['id'],)).fetchone()
        db.execute("UPDATE ingestion_turn_inputs SET state='released' WHERE turn_id=?", (row['id'],))
        waiters = db.execute("SELECT id FROM ingestion_subjects WHERE state='waiting' AND reason=? ORDER BY ready_order,id",
                             ('shared_input:' + input_row['input_key'],)).fetchall()
        for waiter in waiters:
            db.execute("UPDATE ingestion_subjects SET state='ready',reason=NULL,ready_order=? WHERE id=?", (_next_order(db), waiter['id']))


def abandon_unlaunched_turn(repo, job, turn, disposition='ready', reason=None):
    """Fence the launch gate before releasing a reserved turn that needed no child process."""
    if not isinstance(turn, dict) or disposition not in SUBJECT_STATES:
        raise ValueError('Invalid unlaunched CPU turn')
    with transaction(repo) as db:
        lock_admission_pool(db)
        # Physical cleanup must remain possible after business acknowledgement or route revocation.
        # The CAS competes with the supervisor's launch claim, so only one can win.
        receipt = {'turn_id': turn['id'], 'lease_token': turn['lease_token'], 'confirmed_exit': True,
                   'process_started': False, 'pid': 0, 'reason': 'launch_never_claimed'}
        row = db.execute('''UPDATE processing_turns SET state='stopping',process_receipt=?
            WHERE id=? AND job_id=? AND lease_token=? AND state='running' AND process_receipt IS NULL RETURNING id''',
            (encode(receipt), turn['id'], job['id'], turn['lease_token'])).fetchone()
        if row is None:
            return False
    finish_turn(repo, turn, disposition, reason)
    return True


def _next_order(db):
    return db.execute('UPDATE ingestion_dispatch_state SET sequence=sequence+1 WHERE id=1 RETURNING sequence').fetchone()[0]


def _validate_batch(stage, pinned, policy):
    if 'count' in pinned:
        limit = policy['preview_pages'] if stage == 'preview' else policy['layout_pages'] if stage in ('layout', 'ocr') else policy['native_pages']
        if type(pinned['count']) is not int or not 1 <= pinned['count'] <= limit:
            raise ValueError('Page batch exceeds the persisted stage limit')
    if 'first' in pinned and (type(pinned['first']) is not int or pinned['first'] < 1 or stage == 'preview' and pinned['first'] != 1):
        raise ValueError('Invalid physical page batch start')


def _yield_admission(db, job, reason):
    verify_lease(db, job)
    db.execute("""UPDATE worker_jobs SET state='queued',attempts=attempts-1,lease_token=NULL,lease_until=NULL,
        available_at=?,last_error=?,updated_at=? WHERE id=?""", (int(time.time()) + 1, reason, int(time.time()), job['id']))
    return {'admitted': False, 'reason': reason}
