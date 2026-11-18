"""Pin and attest one immutable iaia quarantine destination per exact upload intent."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import time
import uuid

import psycopg
from psycopg.pq import TransactionStatus
from wire import DIGEST, ID, REV, UUID, check

from .work_quota import MAX_UPLOAD_BYTES

_SCOPE = ('str', 3, 63, r'[a-z0-9][a-z0-9-]{1,61}[a-z0-9]')
_KEY = ('str', 47, 47, r'f43-quarantine/[0-9a-f]{32}')
_REF = 'owner_id=%s AND object_id=%s AND generation=%s AND authorization_revision=%s'
_TABLE = 'public.dentro_iaia_upload_stage'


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


def _binding(ref, scope, size, checksum):
    if type(ref) is not tuple or len(ref) != 4:
        raise ValueError('An exact upload reference is required')
    for value, rule in zip(ref, (UUID, ID, REV, REV)):
        check(value, rule)
    check(scope, _SCOPE)
    check(size, ('int', 1, MAX_UPLOAD_BYTES))
    check(checksum, DIGEST)
    return (*ref, scope, size, checksum)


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
                key, initial = inserted[0], True
            else:
                # A new read sees the committed contender after a conflicting insert has waited.
                existing = connection.execute(f'''SELECT storage_key,storage_scope,byte_count,content_digest
                    FROM {_TABLE} WHERE {_REF}''', ref).fetchone()
                if existing is None:
                    raise StageUnavailable('The existing quarantine pin disappeared')
                key, existing_scope, existing_size, existing_checksum = existing
                if (existing_scope, existing_size, existing_checksum) != (scope, size, checksum):
                    raise StageConflict('The quarantine payload or scope conflicts with its pin')
                initial = False
        return Stage(key, size, checksum), initial

    def mark_quarantined(self, ref, scope, stage, deadline):
        """Commit the exact verified pending pin after the gateway's fresh VPS check."""
        if type(stage) is not Stage:
            raise ValueError('An exact quarantine stage is required')
        binding = _binding(ref, scope, stage.size, stage.checksum)
        check(stage.key, _KEY)
        where = f'{_REF} AND storage_scope=%s AND byte_count=%s AND content_digest=%s AND storage_key=%s'
        params = (*binding, stage.key)
        with self._transaction(deadline) as connection:
            updated = connection.execute(f'''UPDATE {_TABLE} SET state='quarantined',verified_at=clock_timestamp()
                WHERE {where} AND state='pending' RETURNING 1''', params).fetchone()
            if updated is None:
                verified = connection.execute(f'''SELECT 1 FROM {_TABLE}
                    WHERE {where} AND state='quarantined' ''', params).fetchone()
                if verified is None:
                    raise StageConflict('The verified quarantine pin differs from the committed pin')
