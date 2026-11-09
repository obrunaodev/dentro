"""Independently stop a controlled CPU process when its worker, lease or deadline is lost."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager

from .ingestion_routes import guard_routes, verify_job_routes
from .ingestion_storage import encode, identifier
from .job_queue import LeaseLost, verify_lease


class ExecutionRepository:
    """Open bounded execution connections without replaying application schema migration."""
    def __init__(self, locator):
        if (not isinstance(locator, dict) or set(locator) not in ({'sqlite_path'}, {'database_url'})
                or not all(isinstance(value, str) and 1 <= len(value) <= 16384 for value in locator.values())):
            raise ValueError('Invalid private execution database locator')
        self.locator = locator

    @contextmanager
    def connection(self):
        if 'database_url' in self.locator:
            import psycopg
            from psycopg.conninfo import make_conninfo, conninfo_to_dict
            from .postgres import Connection, row_factory
            values = conninfo_to_dict(self.locator['database_url'])
            options = values.get('options', '') + ' -cstatement_timeout=1500 -clock_timeout=1000'
            with psycopg.connect(make_conninfo(self.locator['database_url'], connect_timeout=2, options=options), row_factory=row_factory) as db:
                yield Connection(db)
        else:
            import sqlite3
            db = sqlite3.connect('file:' + self.locator['sqlite_path'] + '?mode=rw', uri=True, timeout=1)
            db.row_factory = sqlite3.Row
            try:
                with db:
                    yield db
            finally:
                db.close()


def execution_locator(repo):
    """Pass credentials through private stdin, never command arguments or process receipts."""
    if isinstance(repo, ExecutionRepository):
        return repo.locator
    return {'database_url': repo.database_url} if hasattr(repo, 'database_url') else {'sqlite_path': str(Path(repo.path).resolve())}


def supervise(repo, job, turn, command, liveness_fd, receipt_directory):
    """Own the complete child process group until it has exited and been reaped."""
    if (not isinstance(command, list) or not command or any(not isinstance(part, str) or not part for part in command)
            or type(liveness_fd) is not int or liveness_fd < 0):
        raise ValueError('Invalid controlled CPU process')
    _subreaper()
    policy = turn['payload']['policy']
    _check_ownership(repo, job, turn)
    seconds = max(0, min(turn['deadline'] - time.time(), policy['preview_seconds'] if turn['payload']['stage'] == 'preview' else policy['batch_seconds']))
    if seconds <= 0:
        raise ValueError('CPU turn deadline expired before process launch')
    launch = _claim_launch(repo, job, turn)
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
                                   env={**os.environ, 'DENTRO_CONTROLLED_TURN': turn['id']}, close_fds=True)
    except OSError:
        receipt = {'turn_id': turn['id'], 'lease_token': turn['lease_token'], 'launch_id': launch,
            'confirmed_exit': True, 'pid': 0, 'process_started': False, 'reason': 'launch_failed', 'finished_at': time.time()}
        _save_receipt(receipt_directory, receipt)
        persist_exit_receipt(repo, receipt)
        return {'receipt': receipt, 'output': '', 'complete': False}
    output, reason = b'', 'finished'
    try:
        output, reason = _observe(repo, job, turn, process, liveness_fd, seconds)
    except (OSError, ValueError):
        reason = 'supervisor_io_failure'
    finally:
        stopped = _stop_and_reap(process, policy['termination_grace'])
        os.set_blocking(process.stdout.fileno(), False)
        trailing = process.stdout.read(10 * 1024 * 1024 - len(output) + 1)
        if trailing is not None:
            output += trailing
        if len(output) > 10 * 1024 * 1024:
            output, reason = output[:10 * 1024 * 1024], 'output_limit'
        process.stdout.close()
    receipt = {'turn_id': turn['id'], 'lease_token': turn['lease_token'], 'confirmed_exit': stopped,
        'launch_id': launch, 'supervisor_pid': os.getpid(),
        'pid': process.pid, 'returncode': process.returncode, 'reason': reason,
        'output_sha256': hashlib.sha256(output).hexdigest(), 'finished_at': time.time()}
    _save_receipt(receipt_directory, receipt)
    persist_exit_receipt(repo, receipt)
    return {'receipt': receipt, 'output': output.decode('utf-8'), 'complete': reason == 'finished' and process.returncode == 0}


def _subreaper():
    if not sys.platform.startswith('linux'):
        raise RuntimeError('Controlled CPU execution requires the Linux worker runtime')
    # Reap grandchildren after a worker/helper exits; a zombie is not confirmed physical termination.
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), 'Cannot enable CPU child subreaper')


def _claim_launch(repo, job, turn):
    launch = uuid.uuid4().hex
    with repo.connection() as db:
        verify_lease(db, job)
        row = db.execute('''UPDATE processing_turns SET process_receipt=? WHERE id=? AND lease_token=?
            AND process_receipt IS NULL AND state='running' RETURNING id''',
            (encode({'launch_id': launch, 'supervisor_pid': os.getpid(), 'confirmed_exit': False}), turn['id'], turn['lease_token'])).fetchone()
        if row is None:
            raise ValueError('A supervisor already owns this physical turn')
    return launch


def _check_ownership(repo, job, turn):
    with repo.connection() as db:
        guard_routes(db, job['kind'], job['payload'])
        row = db.execute('SELECT state,job_id,lease_token,lease_until,deadline FROM processing_turns WHERE id=?', (turn['id'],)).fetchone()
        if (row is None or row['state'] != 'running' or row['job_id'] != job['id']
                or row['lease_token'] != turn['lease_token'] or row['lease_until'] <= time.time() or row['deadline'] <= time.time()):
            raise ValueError('CPU turn no longer owns its physical execution lease')
        # Watchdogs observe ownership; result commits still take the exclusive lease check.
        # A row/write lock here can falsely stop a healthy turn during heartbeat renewal.
        verify_job_routes(db, job['id'])
        owned = db.execute('''SELECT id FROM worker_jobs WHERE id=? AND lease_token=?
            AND state='running' AND lease_until>?''', (job['id'], job['lease_token'], time.time())).fetchone()
        if owned is None:
            raise LeaseLost('Worker no longer owns this job')


def _observe(repo, job, turn, process, liveness_fd, seconds):
    output, deadline, next_check = bytearray(), time.monotonic() + seconds, 0
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ, 'output')
        selector.register(liveness_fd, selectors.EVENT_READ, 'owner')
        while True:
            if time.monotonic() >= deadline:
                return bytes(output), 'deadline'
            for key, _ in selector.select(min(.25, max(0, deadline - time.monotonic()))):
                if key.data == 'owner':
                    os.read(liveness_fd, 1)
                    return bytes(output), 'deadline' if time.time() >= turn['deadline'] else 'worker_or_renewal_lost'
                chunk = os.read(process.stdout.fileno(), 65536)
                if chunk:
                    output.extend(chunk)
                    if len(output) > 10 * 1024 * 1024:
                        return bytes(output[:10 * 1024 * 1024]), 'output_limit'
                else:
                    selector.unregister(process.stdout)
            # WNOWAIT keeps the leader PID reserved until every group member has been signalled.
            if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                return bytes(output), 'finished'
            if time.monotonic() >= next_check:
                try:
                    _check_ownership(repo, job, turn)
                except Exception:
                    # Database/network validation is a boundary: inability to prove ownership stops CPU work.
                    return bytes(output), 'deadline' if time.time() >= turn['deadline'] else 'lease_or_database_lost'
                next_check = time.monotonic() + .5


def _stop_and_reap(process, grace):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + grace
    process.wait(timeout=grace)
    while time.monotonic() < deadline:
        children = [int(value) for value in Path(f'/proc/self/task/{os.getpid()}/children').read_text().split()]
        if not children:
            return True
        for child in children:
            # Unreaped child PIDs cannot be reused; adopted helpers may have created their own sessions.
            try:
                os.kill(child, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(child, os.WNOHANG)
        time.sleep(.01)
    return False


def _save_receipt(directory, receipt):
    root = Path(directory).resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / (identifier(receipt['turn_id']) + '.exit.json')
    temporary = root / (receipt['turn_id'] + '.' + str(os.getpid()) + '.tmp')
    with temporary.open('x') as handle:
        os.chmod(temporary, 0o600)
        handle.write(encode(receipt))
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(target)


def persist_exit_receipt(repo, receipt):
    """Persist cleanup evidence even after a business lease is fenced; it cannot apply extracted facts."""
    if (not isinstance(receipt, dict) or receipt.get('confirmed_exit') is not True or type(receipt.get('pid')) is not int
            or receipt['pid'] < 0 or receipt['pid'] == 0 and not (
                receipt.get('process_started') is False and receipt.get('reason') == 'launch_failed')
            or not isinstance(receipt.get('reason'), str)):
        raise ValueError('Physical process exit was not confirmed')
    with repo.connection() as db:
        row = db.execute('SELECT lease_token,process_receipt FROM processing_turns WHERE id=?', (identifier(receipt.get('turn_id')),)).fetchone()
        if row is None or row['lease_token'] != receipt.get('lease_token'):
            raise ValueError('Physical receipt belongs to another turn owner')
        previous = json.loads(row['process_receipt']) if row['process_receipt'] is not None else None
        if previous is None or previous.get('launch_id') != receipt.get('launch_id'):
            raise ValueError('Physical exit belongs to another supervisor launch')
        if previous.get('confirmed_exit') is True and row['process_receipt'] != encode(receipt):
            raise ValueError('A different physical exit receipt is already retained')
        db.execute("UPDATE processing_turns SET process_receipt=?,state='stopping' WHERE id=? AND state='running'", (encode(receipt), receipt['turn_id']))


def recover_exit_receipts(repo, directory):
    """Recover only occupied turns from private exit files after a database outage or worker death."""
    from .ingestion_admission_pool import finish_turn
    if not isinstance(directory, (str, Path)):
        raise ValueError('Invalid physical receipt directory')
    _fence_unlaunched_turns(repo)
    root = Path(directory).resolve()
    with repo.connection() as db:
        rows = db.execute("""SELECT turn.id,turn.lease_token,turn.deadline,turn.process_receipt,
            job.state AS job_state,job.lease_token AS job_token,job.lease_until AS job_until
            FROM processing_turns turn LEFT JOIN worker_jobs job ON job.id=turn.job_id
            WHERE turn.state IN ('running','stopping') ORDER BY turn.slot LIMIT 100""").fetchall()
    recovered, waiting, active = [], [], []
    for row in rows:
        # A confirmed child exit precedes the worker's result commit. Give the worker its
        # fixed turn deadline and termination grace, and never steal a still-live job lease.
        live = row['job_state'] == 'running' and row['job_token'] == row['lease_token'] and row['job_until'] > time.time()
        if live or row['deadline'] + 10 > time.time():
            active.append(row['id'])
            continue
        stored = json.loads(row['process_receipt']) if row['process_receipt'] is not None else None
        if stored is not None and stored.get('confirmed_exit') is True:
            finish_turn(repo, {'id': row['id'], 'lease_token': row['lease_token']}, 'waiting', 'recovery_requires_revalidation')
            recovered.append(row['id'])
            continue
        target = root / (row['id'] + '.exit.json')
        if target.parent != root:
            raise ValueError('Invalid occupied turn identity')
        if not target.exists():
            waiting.append(row['id'])
            continue
        if target.stat().st_size > 65536:
            raise ValueError('Physical receipt exceeds its validated limit')
        receipt = json.loads(target.read_text())
        if receipt.get('turn_id') != row['id']:
            raise ValueError('Physical receipt names a different turn')
        persist_exit_receipt(repo, receipt)
        finish_turn(repo, {'id': row['id'], 'lease_token': row['lease_token']}, 'waiting', 'recovery_requires_revalidation')
        recovered.append(row['id'])
    return {'recovered': recovered, 'physical_exit_unconfirmed': waiting, 'awaiting_worker': active}


def _fence_unlaunched_turns(repo):
    from .ingestion_storage import lock_admission_pool, transaction
    now = int(time.time())
    with transaction(repo) as db:
        lock_admission_pool(db)
        rows = db.execute("SELECT * FROM processing_turns WHERE state='running' AND process_receipt IS NULL ORDER BY slot LIMIT 100").fetchall()
        for row in rows:
            suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
            job = db.execute('SELECT state,lease_token,lease_until FROM worker_jobs WHERE id=?' + suffix, (row['job_id'],)).fetchone()
            live = (job is not None and job['state'] == 'running' and job['lease_token'] == row['lease_token'] and job['lease_until'] > now)
            if live or row['deadline'] + 10 > now:
                continue
            receipt = {'turn_id': row['id'], 'lease_token': row['lease_token'], 'confirmed_exit': True,
                       'process_started': False, 'pid': 0, 'reason': 'launch_never_claimed', 'finished_at': now}
            # This CAS races the launch gate itself. Only its winner may prove that no child can start.
            db.execute("""UPDATE processing_turns SET process_receipt=?,state='stopping' WHERE id=?
                AND process_receipt IS NULL AND state='running'""", (encode(receipt), row['id']))


def main():
    """Read one private supervisor request from stdin inside the existing Linux image."""
    request = json.loads(sys.stdin.buffer.read(1024 * 1024 + 1))
    result = supervise(ExecutionRepository(request['database']), request['job'], request['turn'], request['command'],
                       request['liveness_fd'], request['receipt_directory'])
    print(json.dumps(result, ensure_ascii=False, allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
