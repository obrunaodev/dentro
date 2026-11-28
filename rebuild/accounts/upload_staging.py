"""Pin and attest one immutable iaia quarantine destination per exact upload intent."""
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
import time
import uuid

import psycopg
from psycopg.pq import TransactionStatus
from rebuild.delivery.contract import DIGEST, ID, REV, UUID, check

from rebuild.accounts.work_quota import MAX_UPLOAD_BYTES

_SCOPE = ('str', 3, 63, r'[a-z0-9][a-z0-9-]{1,61}[a-z0-9]')
_KEY = ('str', 47, 47, r'f43-quarantine/[0-9a-f]{32}')
_REF = 'owner_id=%s AND object_id=%s AND generation=%s AND authorization_revision=%s'
_TABLE = 'public.dentro_iaia_upload_stage'
_PIN = f'{_REF} AND storage_scope=%s AND byte_count=%s AND content_digest=%s AND storage_key=%s'
_LEASE = 'retry_id IS NOT DISTINCT FROM %s AND retry_expires_at IS NOT DISTINCT FROM %s'
_RETRYABLE = "state='pending' AND retry_id IS NULL AND claimed_at<=clock_timestamp()-make_interval(secs=>%s)"
MAX_ATTEMPT_SECONDS = 15
INITIAL_GRACE_SECONDS = MAX_ATTEMPT_SECONDS
RETRY_LEASE_SECONDS = MAX_ATTEMPT_SECONDS


class StageConflict(Exception):
    """The exact upload intent is already pinned to a different payload or storage scope."""


class StageUnavailable(Exception):
    """The iaia reservation could not be committed or confirmed."""


@dataclass(frozen=True)
class Stage:
    """Hold the private S3 destination and expected bytes inside the gateway."""

    key: str = field(repr=False)
    size: int
    checksum: str = field(repr=False)
    retry_id: uuid.UUID | None = field(default=None, repr=False)
    retry_expires_at: datetime | None = field(default=None, repr=False)
    can_retry: bool = field(default=False, repr=False, compare=False)


def _binding(ref, scope, size, checksum):
    if type(ref) is not tuple or len(ref) != 4:
        raise ValueError('An exact upload reference is required')
    for value, rule in zip(ref, (UUID, ID, REV, REV)):
        check(value, rule)
    check(scope, _SCOPE)
    check(size, ('int', 1, MAX_UPLOAD_BYTES))
    check(checksum, DIGEST)
    return (*ref, scope, size, checksum)


def _stage_binding(ref, scope, stage):
    if type(stage) is not Stage or (stage.retry_id is None) != (stage.retry_expires_at is None):
        raise ValueError('An exact quarantine stage is required')
    if stage.retry_id is not None and (type(stage.retry_id) is not uuid.UUID or stage.retry_id.version != 4
            or type(stage.retry_expires_at) is not datetime or stage.retry_expires_at.utcoffset() is None):
        raise ValueError('An exact quarantine retry lease is required')
    check(stage.key, _KEY)
    return (*_binding(ref, scope, stage.size, stage.checksum), stage.key)


def _remaining_ms(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Quarantine reservation deadline exceeded')
    return max(1, min(1000, int(remaining * 1000)))


class DurableStageStore:
    """Commit each claim and verification independently on a fresh iaia connection."""

    def __init__(self, connect):
        if not callable(connect):
            raise ValueError('An iaia connection factory is required')
        self._connect = connect

    @contextmanager
    def _transaction(self, deadline):
        _remaining_ms(deadline)
        try:
            with self._connect() as connection:
                if (connection.info.transaction_status != TransactionStatus.IDLE
                        or connection.info.dbname != 'dentro_iaia'
                        or connection.info.user != 'dentro_iaia_app'):
                    raise StageUnavailable('A fresh iaia app connection is required')
                with connection.transaction():
                    connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
                    timeout = str(_remaining_ms(deadline))
                    connection.execute("SELECT set_config('statement_timeout',%s,true),"
                                       "set_config('lock_timeout',%s,true)", (timeout, timeout))
                    yield connection
                    _remaining_ms(deadline)
        except psycopg.Error:
            raise StageUnavailable('The iaia reservation transaction failed') from None

    def claim(self, ref, scope, size, checksum, deadline):
        """Persist the pin and grant the initial write only to the committed inserter."""
        binding = _binding(ref, scope, size, checksum)
        proposed = 'f43-quarantine/' + uuid.uuid4().hex
        with self._transaction(deadline) as connection:
            inserted = connection.execute(f'''INSERT INTO {_TABLE}
                (owner_id,object_id,generation,authorization_revision,storage_scope,byte_count,content_digest,storage_key)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (owner_id,object_id,generation,authorization_revision) DO NOTHING
                RETURNING storage_key''', (*binding, proposed)).fetchone()
            if inserted is not None:
                stage, initial = Stage(inserted[0], size, checksum), True
            else:
                # A new read sees the committed contender after a conflicting insert has waited.
                existing = connection.execute(f'''SELECT storage_key,storage_scope,byte_count,content_digest,
                    retry_id,retry_expires_at,({_RETRYABLE})
                    FROM {_TABLE} WHERE {_REF}''', (INITIAL_GRACE_SECONDS, *ref)).fetchone()
                if existing is None:
                    raise StageUnavailable('The existing quarantine pin disappeared')
                key, existing_scope, existing_size, existing_checksum, retry_id, retry_expires_at, can_retry = existing
                if (existing_scope, existing_size, existing_checksum) != (scope, size, checksum):
                    raise StageConflict('The quarantine payload or scope conflicts with its pin')
                stage, initial = Stage(key, size, checksum, retry_id, retry_expires_at, can_retry), False
        return stage, initial

    def claim_retry(self, ref, scope, stage, deadline):
        """Consume the sole retry lease for an exact pin after a trusted scoped absence."""
        params = _stage_binding(ref, scope, stage)
        if not stage.can_retry:
            return None
        token = uuid.uuid4()
        with self._transaction(deadline) as connection:
            claimed = connection.execute(f'''UPDATE {_TABLE}
                SET retry_id=%s,retry_expires_at=clock_timestamp()+make_interval(secs=>%s)
                WHERE {_PIN} AND {_RETRYABLE}
                RETURNING retry_expires_at''', (token, RETRY_LEASE_SECONDS, *params, INITIAL_GRACE_SECONDS)).fetchone()
        if claimed is None:
            return None
        return replace(stage, retry_id=token, retry_expires_at=claimed[0], can_retry=False)

    def current_retry_deadline(self, ref, scope, stage, deadline):
        """Check the exact pending lease before sending its only conditional write."""
        params = (*_stage_binding(ref, scope, stage), stage.retry_id, stage.retry_expires_at)
        started = time.monotonic()
        with self._transaction(deadline) as connection:
            remaining = connection.execute(f'''SELECT EXTRACT(EPOCH FROM retry_expires_at-clock_timestamp())
                FROM {_TABLE} WHERE {_PIN} AND {_LEASE} AND state='pending'
                  AND retry_expires_at>clock_timestamp()''', params).fetchone()
        if remaining is None:
            raise StageConflict('The quarantine retry lease is no longer current')
        # Sampling monotonic time before the query gives a conservative cutoff.
        lease_deadline = started + float(remaining[0])
        _remaining_ms(min(deadline, lease_deadline))
        return lease_deadline

    def mark_quarantined(self, ref, scope, stage, deadline, *, retry_holder=False):
        """Commit verified bytes with the exact current lease and fresh VPS proof."""
        params = (*_stage_binding(ref, scope, stage), stage.retry_id, stage.retry_expires_at)
        if retry_holder and stage.retry_id is None:
            raise StageConflict('The retry lease is missing')
        holder = 'retry_expires_at>clock_timestamp()'
        recovery = '(retry_id IS NULL OR retry_expires_at<=clock_timestamp())'
        guard = holder if retry_holder else recovery
        completed_guard = holder if retry_holder else 'TRUE'
        with self._transaction(deadline) as connection:
            # The lease may expire while waiting for the row even when its fields remain unchanged.
            locked = connection.execute(f'SELECT 1 FROM {_TABLE} WHERE {_PIN} AND {_LEASE} FOR UPDATE',
                                        params).fetchone()
            if locked is None:
                raise StageConflict('The verified quarantine pin or lease differs from the committed state')
            updated = connection.execute(f'''UPDATE {_TABLE} SET state='quarantined',verified_at=clock_timestamp()
                WHERE {_PIN} AND {_LEASE} AND {guard} AND state='pending' RETURNING 1''', params).fetchone()
            if updated is None:
                verified = connection.execute(f'''SELECT 1 FROM {_TABLE}
                    WHERE {_PIN} AND {_LEASE} AND {completed_guard} AND state='quarantined' ''', params).fetchone()
                if verified is None:
                    raise StageConflict('The verified quarantine pin or lease differs from the committed state')
