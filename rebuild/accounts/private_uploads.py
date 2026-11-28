"""Persist and resolve owner-scoped browser uploads in the VPS PostgreSQL authority."""
from dataclasses import dataclass
import uuid

from rebuild.catalog.wire import OBJECT
from rebuild.delivery.contract import DIGEST, UUID, check

from rebuild.accounts import private_authority as authority, store, work_quota


class UploadMissing(Exception):
    """The upload is absent or outside the current owner's authority."""


@dataclass(frozen=True)
class Upload:
    """A browser upload joined to its exact ownership and quota records."""

    ref: authority.ObjectRef
    handle: uuid.UUID
    command_id: uuid.UUID
    filename: str
    byte_count: int
    sha256: str
    quota_state: str
    withdrawn: bool
    queued: bool

    def summary(self):
        """Expose only metadata needed by the authorized browser."""
        if self.quota_state == 'completed':
            state = 'ready'
        elif self.quota_state == 'dispatched':
            state = 'processing' if self.queued else 'pending'
        else:
            state = 'failed'
        return {'id': self.ref.object_id, 'filename': self.filename, 'byte_count': self.byte_count, 'status': state}


_UPLOADS = '''SELECT p.object_id,p.generation,p.authorization_revision,q.handle,p.command_id,
    p.filename,q.max_bytes,p.expected_digest,q.state,p.withdrawn_at IS NOT NULL,o.message_id IS NOT NULL
    FROM dentro_app_private_object p JOIN dentro_app_work_reservation q
      ON (q.owner_id,q.dispatch_id)=(p.owner_id,p.command_id)
    LEFT JOIN dentro_app_command_outbox o ON o.message_id=p.command_id
    WHERE p.owner_id=%s AND p.filename IS NOT NULL'''


def _upload(owner, row):
    return Upload(authority.ObjectRef(owner, *row[:3]), *row[3:])


def _find(connection, owner, object_id):
    row = connection.execute(_UPLOADS + ' AND p.object_id=%s ORDER BY p.generation DESC LIMIT 1',
                             (owner, object_id)).fetchone()
    return None if row is None else _upload(owner, row)


def _session(connection, token, csrf):
    if csrf is None:
        raise store.Denied
    return store.identity(connection, token, csrf)[0]


def create_upload(connection, token, csrf, value, limits):
    """Reserve the exact expected PDF and keep owner-scoped retries idempotent."""
    check(value, {'request_id': UUID, 'filename': ('str', 1, 180, r'[^/\\\x00-\x1f\x7f-\x9f\ud800-\udfff]+'),
                  'byte_count': OBJECT['byte_count'], 'sha256': DIGEST})
    request_id, filename, size, checksum = (value[key] for key in ('request_id', 'filename', 'byte_count', 'sha256'))
    if not filename.strip() or len(filename.encode('utf-8')) > 255:
        raise ValueError('Invalid upload filename')
    with connection.transaction():
        owner = _session(connection, token, csrf)
        prior = _find(connection, owner, request_id)
        if prior is not None:
            if prior.withdrawn or (prior.filename, prior.byte_count, prior.sha256) != (filename, size, checksum):
                raise store.Conflict
            _check_revision(connection, prior)
            return prior.summary()
        if connection.execute('''SELECT 1 FROM dentro_app_private_object
            WHERE owner_id=%s AND object_id=%s AND purged_at IS NOT NULL''', (owner, request_id)).fetchone():
            raise store.Conflict
        work = work_quota.Work('upload', request_id, 1, size)
        reservation = work_quota.reserve(connection, token, csrf, uuid.UUID(request_id), work, limits)
        intent = authority.open_upload(connection, token, csrf, reservation.handle, uuid.uuid4())
        connection.execute('''UPDATE dentro_app_private_object SET filename=%s,expected_digest=%s
            WHERE command_id=%s''', (filename, checksum, intent.command_id))
        return _find(connection, owner, request_id).summary()


def _check_revision(connection, upload):
    if authority._live_revision(connection, upload.ref.owner_id) != upload.ref.authorization_revision:
        raise UploadMissing


def list_uploads(connection, token):
    """List current browser uploads for a live owner."""
    with connection.transaction():
        owner = store.identity(connection, token)[0]
        rows = connection.execute(_UPLOADS + ''' AND p.withdrawn_at IS NULL
            AND p.authorization_revision=(SELECT authorization_revision FROM dentro_app_account WHERE owner_id=%s)
            ORDER BY q.expires_at DESC,p.object_id LIMIT 500''', (owner, owner)).fetchall()
        return [_upload(owner, row).summary() for row in rows]


def resolve_upload(connection, token, object_id, *, csrf=None):
    """Resolve one exact active upload from a valid browser session."""
    check(object_id, UUID)
    with connection.transaction():
        owner = store.identity(connection, token, csrf)[0]
        upload = _find(connection, owner, object_id)
        if upload is None or upload.withdrawn:
            raise UploadMissing
        _check_revision(connection, upload)
        return upload


def fail_upload(connection, token, csrf, object_id):
    """Release an exact unqueued reservation after verified parser rejection."""
    with connection.transaction():
        upload = resolve_upload(connection, token, object_id, csrf=csrf)
        if not upload.queued and upload.quota_state == 'dispatched':
            work_quota.reconcile_terminal(connection, upload.ref.owner_id, upload.handle, upload.command_id, 'failed', None)
        return _find(connection, upload.ref.owner_id, object_id).summary()


def withdraw_upload(connection, token, csrf, object_id):
    """Close access immediately and leave an exact, durable physical purge intent."""
    check(object_id, UUID)
    with connection.transaction():
        owner = _session(connection, token, csrf)
        changed = connection.execute('''UPDATE dentro_app_private_object
            SET withdrawn_at=coalesce(withdrawn_at,clock_timestamp())
            WHERE owner_id=%s AND object_id=%s AND (filename IS NOT NULL OR purged_at IS NOT NULL)
            RETURNING 1''', (owner, object_id)).fetchone()
        if changed is None:
            raise UploadMissing


def next_purge(connection, *, after=None):
    """Resolve one withdrawn or revoked browser object that needs remote cleanup."""
    with connection.transaction():
        row = connection.execute('''SELECT p.owner_id,p.object_id FROM dentro_app_private_object p
            JOIN dentro_app_account a USING (owner_id) WHERE p.filename IS NOT NULL AND p.purged_at IS NULL
              AND (%s::uuid IS NULL OR p.command_id>%s)
              AND (p.withdrawn_at IS NOT NULL OR a.disabled_at IS NOT NULL
                   OR p.authorization_revision<>a.authorization_revision)
            ORDER BY p.command_id LIMIT 1''', (after, after)).fetchone()
        return None if row is None else _find(connection, *row)


def confirm_purge(connection, upload):
    """Release bytes from quota only after the bound gateway confirms physical deletion."""
    with connection.transaction():
        live = authority._live_revision(connection, upload.ref.owner_id)
        if live is None:
            connection.execute('SELECT owner_id FROM dentro_app_account WHERE owner_id=%s FOR UPDATE',
                               (upload.ref.owner_id,))
        row = connection.execute('''UPDATE dentro_app_private_object
            SET withdrawn_at=coalesce(withdrawn_at,clock_timestamp()),purged_at=clock_timestamp(),
                filename=NULL,expected_digest=NULL
            WHERE command_id=%s AND purged_at IS NULL
              AND (withdrawn_at IS NOT NULL OR authorization_revision IS DISTINCT FROM %s)
            RETURNING command_id''', (upload.command_id, live)).fetchone()
        if row is not None:
            connection.execute('''UPDATE dentro_app_work_reservation SET state='cancelled',settled_bytes=NULL
                WHERE owner_id=%s AND handle=%s AND dispatch_id=%s AND state IN ('dispatched','completed')''',
                (upload.ref.owner_id, upload.handle, upload.command_id))
