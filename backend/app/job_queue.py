"""Lease durable work transactionally, with fencing against expired worker ownership."""
import json
import re
import time
import uuid
from contextlib import nullcontext
from dataclasses import dataclass


@dataclass(frozen=True)
class Acknowledged:
    """Mark a handler result whose durable result and queue acknowledgement committed together."""
    outcome: str


class LeaseLost(RuntimeError):
    """Reject a result from a worker whose job has expired or changed owners."""


def verify_lease(db, job, now=None):
    """Lock a live lease inside the transaction that persists the worker's result."""
    from .ingestion_routes import verify_job_routes
    if not isinstance(job, dict) or not isinstance(job.get('id'), str) or not isinstance(job.get('lease_token'), str):
        raise ValueError('Invalid job lease')
    if not hasattr(db, 'raw') and not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    verify_job_routes(db, job['id'])
    _verify_owner(db, job, now)


def _verify_owner(db, job, now=None):
    if not isinstance(job, dict) or not isinstance(job.get('id'), str) or not isinstance(job.get('lease_token'), str):
        raise ValueError('Invalid job lease')
    timestamp = int(time.time()) if now is None else int(now)
    if not hasattr(db, 'raw') and not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    locking = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    row = db.execute('''SELECT id FROM worker_jobs WHERE id=? AND lease_token=?
        AND state='running' AND lease_until>?''' + locking,
        (job['id'], job['lease_token'], timestamp)).fetchone()
    if row is None:
        raise LeaseLost('Worker no longer owns this job')


class JobQueue:
    """Share a bounded retry queue between independent worker processes."""
    def __init__(self, repo, clock=time.time):
        if not callable(clock):
            raise ValueError('Invalid queue clock')
        self.repo, self.clock = repo, clock

    def enqueue(self, kind, key, payload, priority=0, available_at=None, max_attempts=5, transaction=None):
        """Deduplicate work, optionally committing its handoff with the caller's transaction."""
        if not isinstance(kind, str) or not re.fullmatch(r'[a-z][a-z0-9_.]{0,63}', kind):
            raise ValueError('Invalid job kind')
        if not isinstance(key, str) or not 1 <= len(key) <= 240 or not isinstance(payload, dict):
            raise ValueError('Invalid job identity or payload')
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        if len(encoded) > 131072 or type(priority) is not int or not -100 <= priority <= 100:
            raise ValueError('Invalid job payload or priority')
        if type(max_attempts) is not int or not 1 <= max_attempts <= 20:
            raise ValueError('Invalid job retry limit')
        if transaction is not None and not callable(getattr(transaction, 'execute', None)):
            raise ValueError('Invalid queue transaction')
        now = int(self.clock())
        due = now if available_at is None else int(available_at)
        with (self.repo.connection() if transaction is None else nullcontext(transaction)) as db:
            from .ingestion_routes import routed_payload
            from .ingestion_routes import RouteChanged
            try:
                payload = routed_payload(db, kind, payload)
            except RouteChanged:
                return None
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            if len(encoded) > 131072:
                raise ValueError('Invalid routed job payload')
            row = db.execute('''INSERT INTO worker_jobs
                (id,job_key,kind,payload,state,priority,available_at,max_attempts,created_at,updated_at,observation_operation_epoch)
                VALUES (?,?,?,?,'queued',?,?,?,?,?,?) ON CONFLICT(job_key) DO UPDATE SET
                kind=excluded.kind,payload=excluded.payload,state='queued',priority=excluded.priority,
                available_at=excluded.available_at,attempts=0,max_attempts=excluded.max_attempts,
                lease_token=NULL,lease_until=NULL,last_error=NULL,updated_at=excluded.updated_at,
                observation_operation_epoch=excluded.observation_operation_epoch
                WHERE worker_jobs.state IN ('succeeded','cancelled') RETURNING id''',
                (uuid.uuid4().hex, key, kind, encoded, priority, due, max_attempts, now, now,uuid.uuid4().hex)).fetchone()
        return row['id'] if row else None

    def claim(self, kinds, lease_seconds=120, preferred_kind=None):
        """Claim due work using row locks on PostgreSQL and a write transaction in local tests."""
        if not isinstance(kinds, (list, tuple)) or not kinds or any(not isinstance(kind, str) for kind in kinds):
            raise ValueError('Worker kinds are required')
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= 3600:
            raise ValueError('Invalid lease duration')
        if preferred_kind is not None and preferred_kind not in kinds:
            raise ValueError('Preferred job kind must be claimable')
        now = int(self.clock())
        with self.repo.connection() as db:
            if not hasattr(db, 'raw'):
                db.execute('BEGIN IMMEDIATE')
            self._expire(db, now)
            locking = ' FOR UPDATE SKIP LOCKED' if hasattr(db, 'raw') else ''
            slots = ','.join('?' for _ in kinds)
            # After five minutes, oldest due work takes precedence over priority so recurring
            # high-priority producers cannot indefinitely starve history or lease recovery.
            overdue = now - 300
            preference = 'CASE WHEN kind=? THEN 0 ELSE 1 END,' if preferred_kind is not None else ''
            preference_args = (preferred_kind,) if preferred_kind is not None else ()
            row = db.execute(f'''SELECT id FROM worker_jobs WHERE kind IN ({slots}) AND attempts<max_attempts
                AND ((state='queued' AND available_at<=?) OR (state='running' AND lease_until<=?))
                ORDER BY {preference} CASE WHEN available_at<=? THEN 0 ELSE 1 END,
                CASE WHEN available_at<=? THEN available_at END,
                priority DESC,available_at,id LIMIT 1''' + locking,
                (*kinds, now, now, *preference_args, overdue, overdue)).fetchone()
            if row is None:
                return None
            result = db.execute('''UPDATE worker_jobs SET state='running',attempts=attempts+1,
                lease_token=?,lease_until=?,updated_at=? WHERE id=? RETURNING *''',
                (uuid.uuid4().hex, now + lease_seconds, now, row['id'])).fetchone()
        return {**dict(result), 'payload': json.loads(result['payload'])}

    def _expire(self, db, now):
        from .processing_recovery import enqueue_recovery
        locking = ' FOR UPDATE SKIP LOCKED' if hasattr(db, 'raw') else ''
        rows = db.execute("""SELECT * FROM worker_jobs WHERE state='running' AND lease_until<=?
            AND attempts>=max_attempts ORDER BY lease_until,id LIMIT 100""" + locking, (now,)).fetchall()
        for row in rows:
            job = {**dict(row), 'payload': json.loads(row['payload'])}
            db.execute("""UPDATE worker_jobs SET state='dead',lease_token=NULL,lease_until=NULL,
                last_error='Lease expired at retry limit',updated_at=? WHERE id=?""", (now, job['id']))
            enqueue_recovery(self, db, job, now)

    def renew(self, job, lease_seconds=120):
        """Extend only the current unexpired owner's lease."""
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= 3600:
            raise ValueError('Invalid lease duration')
        now = int(self.clock())
        with self.repo.connection() as db:
            verify_lease(db, job, now)
            db.execute('UPDATE worker_jobs SET lease_until=?,updated_at=? WHERE id=?',
                       (now + lease_seconds, now, job['id']))

    def finish(self, job, error=None):
        """Acknowledge success or retain bounded retries without accepting stale results."""
        if error is not None and (not isinstance(error, str) or not error):
            raise ValueError('Invalid job error')
        now = int(self.clock())
        with self.repo.connection() as db:
            verify_lease(db, job, now)
            row = db.execute('SELECT attempts,max_attempts FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            state = 'succeeded' if error is None else 'dead' if row['attempts'] >= row['max_attempts'] else 'queued'
            retry_at = now + min(3600, 30 * 2 ** (row['attempts'] - 1)) if error else now
            db.execute('''UPDATE worker_jobs SET state=?,available_at=?,lease_token=NULL,lease_until=NULL,
                last_error=?,updated_at=? WHERE id=?''', (state, retry_at, error[:1000] if error else None, now, job['id']))
            if state == 'dead':
                from .processing_recovery import enqueue_recovery
                enqueue_recovery(self, db, job, now)

    def defer(self, job, reason, delay=60):
        """Yield a live job for resource backpressure without spending an execution attempt."""
        if not isinstance(reason, str) or not reason or type(delay) is not int or not 1 <= delay <= 3600:
            raise ValueError('Invalid resource deferral')
        now = int(self.clock())
        with self.repo.connection() as db:
            verify_lease(db, job, now)
            db.execute('''UPDATE worker_jobs SET state='queued',available_at=?,updated_at=?,
                attempts=attempts-1,lease_token=NULL,lease_until=NULL,last_error=? WHERE id=?''',
                (now + delay, now, reason[:1000], job['id']))

    def get(self, key):
        """Read one operational job by its deduplication key."""
        if not isinstance(key, str):
            raise ValueError('Invalid job key')
        with self.repo.connection() as db:
            row = db.execute('SELECT * FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
        return {**dict(row), 'payload': json.loads(row['payload'])} if row else None

    def retry(self, job_id):
        """Explicitly return a dead job to the queue without interrupting active workers."""
        if not isinstance(job_id, str) or not job_id:
            raise ValueError('Invalid job identity')
        with self.repo.connection() as db:
            from .ingestion_routes import RouteChanged, guard_routes
            if not hasattr(db, 'raw'):
                db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT kind,payload FROM worker_jobs WHERE id=?', (job_id,)).fetchone()
            if current is None:
                return False
            payload = json.loads(current['payload'])
            try:
                guard_routes(db, current['kind'], payload)
            except RouteChanged:
                return False
            encoded = current['payload']
            # Preserve the operator's request when a peer has already rechecked the shared cache.
            if current['kind'] in ('ingestion_gazette_vision','ingestion_resource_vision') and 'cached_reverify' not in payload:
                payload['explicit_vision_retry'] = True
                encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            row = db.execute('''UPDATE worker_jobs SET state='queued',attempts=0,available_at=?,updated_at=?,
                payload=?,last_error=NULL WHERE id=? AND state='dead' AND kind=? AND payload=? RETURNING id''',
                (int(self.clock()), int(self.clock()), encoded, job_id, current['kind'], current['payload'])).fetchone()
        return row is not None

    def summary(self):
        """Return operational counts without exposing job payloads or lease tokens."""
        with self.repo.connection() as db:
            return [dict(row) for row in db.execute('SELECT kind,state,COUNT(*) AS count FROM worker_jobs GROUP BY kind,state')]

    def promote(self, key, payload):
        """Prioritize an explicit refresh without interrupting a running lease or losing retry accounting."""
        if not isinstance(key, str) or not isinstance(payload, dict):
            raise ValueError('Invalid refresh promotion')
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
        if len(encoded) > 131072:
            raise ValueError('Invalid refresh payload')
        with self.repo.connection() as db:
            from .ingestion_routes import RouteChanged, routed_payload
            if not hasattr(db, 'raw'):
                db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT kind FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
            if current is None:
                return False
            try:
                payload = routed_payload(db, current['kind'], payload)
            except RouteChanged:
                return False
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            if len(encoded) > 131072:
                raise ValueError('Invalid routed refresh payload')
            row = db.execute('''UPDATE worker_jobs SET priority=100,payload=?,available_at=?,updated_at=?
                WHERE job_key=? AND state='queued' AND kind=? RETURNING id''',
                (encoded, int(self.clock()), int(self.clock()), key, current['kind'])).fetchone()
        return row is not None

    def cancel(self, job, reason=None):
        """Retire work whose subscription or configuration is no longer active."""
        if reason is not None and (not isinstance(reason, str) or not reason or len(reason) > 1000):
            raise ValueError('Invalid cancellation reason')
        with self.repo.connection() as db:
            verify_lease(db, job, self.clock())
            db.execute("""UPDATE worker_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,
                last_error=COALESCE(CAST(? AS TEXT),last_error),updated_at=? WHERE id=?""",
                       (reason, int(self.clock()), job['id']))

    def cancel_superseded(self, job, reason):
        """Retire a fenced task using only queue ownership, without applying domain results."""
        if not isinstance(reason, str) or not reason or len(reason) > 1000:
            raise ValueError('Invalid ownership cancellation reason')
        with self.repo.connection() as db:
            _verify_owner(db, job, self.clock())
            db.execute("""UPDATE worker_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,
                last_error=?,updated_at=? WHERE id=?""", (reason, int(self.clock()), job['id']))

    def list(self, limit=100):
        """Expose bounded operational records without returning lease tokens or research payloads."""
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('Invalid job page size')
        with self.repo.connection() as db:
            return [dict(row) for row in db.execute('''SELECT id,job_key,kind,state,attempts,max_attempts,
                available_at,lease_until,last_error,updated_at FROM worker_jobs
                ORDER BY CASE state WHEN 'dead' THEN 0 WHEN 'running' THEN 1 WHEN 'queued' THEN 2 ELSE 3 END,
                updated_at DESC LIMIT ?''', (limit,))]
