"""Reserve owner work before any public acquisition or private transfer is issued."""
from dataclasses import dataclass
import re
import uuid

from rebuild.accounts.store import Conflict, Denied, identity


MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_REVISION = (1 << 53) - 1
TERMINAL = frozenset({'completed', 'failed', 'cancelled'})


class QuotaExceeded(Exception):
    """The owner has no capacity for another reservation or idempotency receipt."""


@dataclass(frozen=True)
class Limits:
    """Explicit operator policy, with no released default values."""

    active_jobs: int
    reserved_and_retained_bytes: int
    idempotency_ids: int
    unissued_seconds: int

    def __post_init__(self):
        if (type(self.idempotency_ids) is not int or not 1 <= self.idempotency_ids <= (1 << 31) - 1
                or type(self.active_jobs) is not int or not 1 <= self.active_jobs <= self.idempotency_ids
                or type(self.reserved_and_retained_bytes) is not int
                or not 0 <= self.reserved_and_retained_bytes <= MAX_REVISION
                or type(self.unissued_seconds) is not int or not 1 <= self.unissued_seconds <= (1 << 31) - 1):
            raise ValueError('Invalid work quota policy')


@dataclass(frozen=True)
class Work:
    """An internal, server-resolved scope and revision, including normalized acquisition bounds."""

    kind: str
    scope_id: str
    revision: int
    max_bytes: int

    def __post_init__(self):
        if (type(self.kind) is not str or self.kind not in ('refresh', 'history', 'upload')
                or type(self.scope_id) is not str
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}', self.scope_id)
                or type(self.revision) is not int or not 1 <= self.revision <= MAX_REVISION
                or type(self.max_bytes) is not int or not 0 <= self.max_bytes <= MAX_UPLOAD_BYTES
                or (self.kind == 'upload') != (self.max_bytes > 0)):
            raise ValueError('Invalid work command')

    def public_key(self):
        """Return the owner-free scope identity for shared public acquisition."""
        if self.kind == 'upload':
            raise ValueError('Private uploads do not have a shared key')
        return self.kind, self.scope_id, self.revision


@dataclass(frozen=True)
class Reservation:
    """Status returned only for the authenticated owner's opaque handle."""

    handle: uuid.UUID
    state: str
    retained_bytes: int | None


def _require_ids(*values):
    if any(type(value) is not uuid.UUID or value.version != 4 for value in values):
        raise ValueError('Canonical UUIDv4 identity required')


def _owner(connection, token, csrf):
    # Mutations must not inherit identity()'s optional CSRF check for reads.
    if csrf is None:
        raise Denied
    return identity(connection, token, csrf)[0]


def _usage(connection, owner):
    return connection.execute('''SELECT count(*),
        count(*) FILTER (WHERE state IN ('reserved','dispatched')),
        coalesce(sum(CASE WHEN state IN ('reserved','dispatched') THEN max_bytes
                          WHEN state='completed' THEN settled_bytes END),0)
        FROM dentro_app_work_reservation WHERE owner_id=%s''', (owner,)).fetchone()


def reserve(connection, token, csrf, request_id, work, limits):
    """Authenticate and reserve one request, aliasing an equivalent active reservation."""
    _require_ids(request_id)
    if type(work) is not Work or type(limits) is not Limits:
        raise ValueError('Validated work command and policy required')
    command = work.kind, work.scope_id, work.revision, work.max_bytes
    with connection.transaction():
        owner = _owner(connection, token, csrf)
        connection.execute('''UPDATE dentro_app_work_reservation SET state='expired'
            WHERE owner_id=%s AND state='reserved' AND expires_at<=clock_timestamp()''', (owner,))
        prior = connection.execute('''SELECT w.kind,w.scope_id,w.scope_revision,w.max_bytes,w.handle,w.state,w.settled_bytes
            FROM dentro_app_work_reservation r JOIN dentro_app_work_reservation w
              ON w.owner_id=r.owner_id AND w.handle=coalesce(r.handle,r.alias_handle)
            WHERE r.owner_id=%s AND r.request_id=%s''', (owner, request_id)).fetchone()
        if prior:
            if prior[:4] != command:
                raise Conflict
            return Reservation(*prior[4:])
        ids, active, charged = _usage(connection, owner)
        if ids >= limits.idempotency_ids:
            raise QuotaExceeded
        return _reserve_new(connection, owner, request_id, command, limits, active, charged)


def _reserve_new(connection, owner, request_id, command, limits, active, charged):
    # A completed upload remains the same immutable generation, even with a new browser request ID.
    prior = connection.execute('''SELECT handle,state,settled_bytes,max_bytes FROM dentro_app_work_reservation
        WHERE owner_id=%s AND kind=%s AND scope_id=%s AND scope_revision=%s
          AND (state IN ('reserved','dispatched') OR (kind='upload' AND state='completed'))''',
        (owner, *command[:3])).fetchone()
    if prior:
        handle, state, settled_bytes, max_bytes = prior
        if max_bytes != command[3]:
            raise Conflict
        connection.execute('INSERT INTO dentro_app_work_reservation(owner_id,request_id,alias_handle) VALUES (%s,%s,%s)',
                           (owner, request_id, handle))
        return Reservation(handle, state, settled_bytes)
    if active >= limits.active_jobs or charged + command[3] > limits.reserved_and_retained_bytes:
        raise QuotaExceeded
    handle = uuid.uuid4()
    connection.execute('''INSERT INTO dentro_app_work_reservation
        (owner_id,request_id,handle,kind,scope_id,scope_revision,max_bytes,state,expires_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,'reserved',clock_timestamp()+%s*interval '1 second')''',
        (owner, request_id, handle, *command, limits.unissued_seconds))
    return Reservation(handle, 'reserved', None)


def status(connection, token, handle):
    """Return status for a live owner's handle without disclosing another owner's work."""
    _require_ids(handle)
    with connection.transaction():
        owner = identity(connection, token)[0]
        row = connection.execute('''SELECT CASE WHEN state='reserved' AND expires_at<=clock_timestamp()
                THEN 'expired' ELSE state END,settled_bytes
            FROM dentro_app_work_reservation WHERE owner_id=%s AND handle=%s''', (owner, handle)).fetchone()
        if row is None:
            raise Denied
        return Reservation(handle, *row)


def mark_dispatched(connection, token, csrf, handle, dispatch_id):
    """Bind issuance to a live reservation within the caller's intent or outbox transaction."""
    _require_ids(handle, dispatch_id)
    with connection.transaction():
        owner = _owner(connection, token, csrf)
        updated = connection.execute('''UPDATE dentro_app_work_reservation AS reservation
            SET state='dispatched',dispatch_id=%s WHERE owner_id=%s AND handle=%s
            AND state='reserved' AND expires_at>clock_timestamp()
            AND NOT EXISTS (SELECT 1 FROM dentro_app_work_reservation AS issued
                            WHERE issued.owner_id=reservation.owner_id AND issued.dispatch_id=%s)
            RETURNING state''', (dispatch_id, owner, handle, dispatch_id)).fetchone()
        if updated:
            return Reservation(handle, 'dispatched', None)
        prior = connection.execute('''SELECT dispatch_id,state,settled_bytes FROM dentro_app_work_reservation
            WHERE owner_id=%s AND handle=%s''', (owner, handle)).fetchone()
        if prior is None:
            raise Denied
        if prior[0] != dispatch_id:
            raise Conflict
        return Reservation(handle, *prior[1:])


def reconcile_terminal(connection, owner, handle, dispatch_id, state, retained_bytes):
    """Settle an exact dispatch after the caller verifies its authoritative terminal outcome."""
    _require_ids(owner, handle, dispatch_id)
    if (type(state) is not str or state not in TERMINAL
            or (state == 'completed' and (type(retained_bytes) is not int or retained_bytes < 0))
            or (state != 'completed' and retained_bytes is not None)):
        raise ValueError('Invalid terminal result')
    with connection.transaction():
        # A disabled account still needs to reconcile its exact in-flight work.
        connection.execute('SELECT owner_id FROM dentro_app_account WHERE owner_id=%s FOR UPDATE', (owner,))
        prior = connection.execute('''SELECT state,settled_bytes,max_bytes FROM dentro_app_work_reservation
            WHERE owner_id=%s AND handle=%s AND dispatch_id=%s''', (owner, handle, dispatch_id)).fetchone()
        if prior is None:
            raise Denied
        previous, settled, maximum = prior
        if previous == state and settled == retained_bytes:
            return Reservation(handle, state, retained_bytes)
        if previous != 'dispatched':
            raise Conflict
        if state == 'completed' and not int(maximum > 0) <= retained_bytes <= maximum:
            raise Conflict
        connection.execute('''UPDATE dentro_app_work_reservation SET state=%s,settled_bytes=%s
            WHERE owner_id=%s AND handle=%s''', (state, retained_bytes, owner, handle))
        return Reservation(handle, state, retained_bytes)
