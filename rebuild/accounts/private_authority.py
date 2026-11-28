"""Keep private object publication and use behind the live VPS account fence."""
from dataclasses import dataclass
from hashlib import sha256
import uuid

from rebuild.delivery.ordered_inbox import commit_in_order
from rebuild.catalog.wire import OBJECT, VERSION, authorize, validate_envelope
from rebuild.delivery.contract import DIGEST, ID, REV, UUID, ContractError, canonical, check, digest

from rebuild.accounts.store import Conflict, Denied, identity
from rebuild.accounts.work_quota import MAX_REVISION, mark_dispatched, reconcile_terminal


def _uuid4(value):
    if type(value) is not uuid.UUID or value.version != 4:
        raise ValueError('VPS UUIDv4 identity required')


@dataclass(frozen=True)
class ObjectRef:
    """Bind an exact private generation to its VPS owner authorization revision."""

    owner_id: uuid.UUID
    object_id: str
    generation: int
    authorization_revision: int

    def __post_init__(self):
        _uuid4(self.owner_id)
        check(self.object_id, ID)
        check(self.generation, REV)
        check(self.authorization_revision, REV)


@dataclass(frozen=True)
class UploadIntent:
    """Provisional metadata for an upload whose bytes remain in quarantine on iaia."""

    ref: ObjectRef
    command_id: uuid.UUID
    max_bytes: int


@dataclass(frozen=True)
class _Record:
    authorization_revision: int
    command_id: uuid.UUID
    content_digest: str | None
    byte_count: int | None
    ready_message_id: uuid.UUID | None
    handle: uuid.UUID
    max_bytes: int
    quota_state: str
    withdrawn: bool
    expected_digest: str | None


def _live_revision(connection, owner):
    row = connection.execute('''SELECT authorization_revision FROM dentro_app_account
        WHERE owner_id=%s AND disabled_at IS NULL FOR UPDATE''', (owner,)).fetchone()
    return row[0] if row is not None else None


def _require_lane(connection):
    # Read without a lane lock. Incoming delivery locks the lane before the owner.
    blocked = connection.execute('''SELECT 1 FROM dentro_app_transfer_lane
        WHERE stream='iaia-events' AND blocked_through>cursor''').fetchone()
    if blocked:
        raise Denied


def _latest(connection, owner, object_id, *, ready_only=False):
    return connection.execute('''SELECT max(generation) FROM dentro_app_private_object
        WHERE owner_id=%s AND object_id=%s AND (NOT %s OR ready_message_id IS NOT NULL)''',
        (owner, object_id, ready_only)).fetchone()[0]


def _record(connection, ref):
    row = connection.execute('''SELECT p.authorization_revision,p.command_id,p.content_digest,p.byte_count,
        p.ready_message_id,q.handle,q.max_bytes,q.state,p.withdrawn_at IS NOT NULL,p.expected_digest
        FROM dentro_app_private_object p JOIN dentro_app_work_reservation q
          ON (q.owner_id,q.dispatch_id)=(p.owner_id,p.command_id)
        WHERE p.owner_id=%s AND p.object_id=%s AND p.generation=%s''',
        (ref.owner_id, ref.object_id, ref.generation)).fetchone()
    return _Record(*row) if row is not None else None


def _pending(connection, ref):
    if _latest(connection, ref.owner_id, ref.object_id) != ref.generation:
        raise Denied
    record = _record(connection, ref)
    if (record is None or record.authorization_revision != ref.authorization_revision
            or record.ready_message_id is not None or record.quota_state != 'dispatched' or record.withdrawn):
        raise Denied
    return record


def _upload_scope(connection, token, csrf, handle):
    if csrf is None:
        raise Denied
    owner = identity(connection, token, csrf)[0]
    revision = _live_revision(connection, owner)
    _require_lane(connection)
    work = connection.execute("""SELECT scope_id,scope_revision,max_bytes FROM dentro_app_work_reservation
        WHERE owner_id=%s AND handle=%s AND kind='upload'""", (owner, handle)).fetchone()
    if work is None:
        raise Denied
    object_id, generation, max_bytes = work
    return ObjectRef(owner, object_id, generation, revision), max_bytes


def _pending_upload(connection, token, csrf, handle):
    _uuid4(handle)
    ref, max_bytes = _upload_scope(connection, token, csrf, handle)
    record = _pending(connection, ref)
    if record.handle != handle or record.max_bytes != max_bytes:
        raise Denied
    return ref, record


def pending_upload(connection, token, csrf, handle):
    """Resolve the current private upload and committed command from a live session and handle."""
    with connection.transaction():
        ref, record = _pending_upload(connection, token, csrf, handle)
        return UploadIntent(ref, record.command_id, record.max_bytes)


def open_upload(connection, token, csrf, handle, command_id):
    """Bind the live session's quota reservation before issuing an upload capability."""
    _uuid4(handle)
    _uuid4(command_id)
    with connection.transaction():
        ref, max_bytes = _upload_scope(connection, token, csrf, handle)
        owner, object_id, generation = ref.owner_id, ref.object_id, ref.generation
        latest = _latest(connection, owner, object_id)
        if latest == generation:
            if _pending(connection, ref).command_id != command_id:
                raise Conflict
            return UploadIntent(ref, command_id, max_bytes)
        if generation != (1 if latest is None else latest + 1):
            raise Conflict
        if mark_dispatched(connection, token, csrf, handle, command_id).state != 'dispatched':
            raise Conflict
        inserted = connection.execute('''INSERT INTO dentro_app_private_object
            (owner_id,object_id,generation,authorization_revision,command_id) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (command_id) DO NOTHING RETURNING command_id''',
            (owner, object_id, generation, ref.authorization_revision, command_id)).fetchone()
        if inserted is None:
            raise Conflict
        return UploadIntent(ref, command_id, max_bytes)


def authorize_use(connection, ref, method):
    """Recheck exact owner, revision and method at use after caller authentication."""
    if type(ref) is not ObjectRef or type(method) is not str:
        raise ValueError('Validated private reference and method required')
    with connection.transaction():
        if _live_revision(connection, ref.owner_id) != ref.authorization_revision:
            raise Denied
        _require_lane(connection)
        if method in ('upload', 'finalize'):
            record = _pending(connection, ref)
            if method == 'upload' and record.content_digest is not None:
                raise Denied
        elif method in ('download', 'citation'):
            # A pending newer upload does not displace an exact still-current publication.
            if _latest(connection, ref.owner_id, ref.object_id, ready_only=True) != ref.generation:
                raise Denied
            record = _record(connection, ref)
            if (record is None or record.authorization_revision != ref.authorization_revision
                    or record.quota_state != 'completed' or record.withdrawn):
                raise Denied
        else:
            raise Denied


def _ingest_payload(ref, record, content_digest, byte_count):
    # Transfer request IDs are lane-wide. Browser request IDs are only owner-scoped.
    return {'owner_id': str(ref.owner_id), 'object_id': ref.object_id, 'generation': ref.generation,
            'authorization_revision': ref.authorization_revision, 'content_digest': content_digest,
            'byte_count': byte_count, 'request_id': str(record.command_id)}


def record_staged(connection, ref, command_id, content_digest, byte_count):
    """Bind verified quarantined bytes once and return the exact frozen private_ingest payload."""
    if type(ref) is not ObjectRef:
        raise ValueError('Validated private reference required')
    _uuid4(command_id)
    check(content_digest, DIGEST)
    check(byte_count, OBJECT['byte_count'])
    with connection.transaction():
        if _live_revision(connection, ref.owner_id) != ref.authorization_revision:
            raise Denied
        _require_lane(connection)
        record = _pending(connection, ref)
        if record.command_id != command_id or byte_count > record.max_bytes:
            raise Conflict
        if record.expected_digest is not None and (content_digest, byte_count) != (record.expected_digest, record.max_bytes):
            raise Conflict
        if record.content_digest is None:
            connection.execute('''UPDATE dentro_app_private_object SET content_digest=%s,byte_count=%s
                WHERE owner_id=%s AND object_id=%s AND generation=%s''',
                (content_digest, byte_count, ref.owner_id, ref.object_id, ref.generation))
        elif (record.content_digest, record.byte_count) != (content_digest, byte_count):
            raise Conflict
        return _ingest_payload(ref, record, content_digest, byte_count)


def _allocate_command(connection):
    row = connection.execute("""INSERT INTO public.dentro_app_command_lane AS lane (stream,allocated)
        VALUES ('vps-commands',1) ON CONFLICT (stream) DO UPDATE SET allocated=lane.allocated+1
        WHERE lane.allocated<%s RETURNING allocated""", (MAX_REVISION,)).fetchone()
    if row is None:
        raise Conflict('The command lane sequence is exhausted')
    return row[0]


def _ingest_envelope(ref, record, sequence):
    payload = _ingest_payload(ref, record, record.content_digest, record.byte_count)
    message = {'schema_version': VERSION, 'message_id': str(record.command_id), 'kind': 'private_ingest',
               'subject': 'vps-transfer', 'audience': 'iaia-transfer', 'stream': 'vps-commands',
               'sequence': sequence, 'payload_digest': digest(payload), 'payload': payload}
    raw = canonical(validate_envelope(message))
    return raw, sha256(raw).hexdigest()


def _saved_ingest(connection, command_id):
    return connection.execute('''SELECT sequence,envelope,envelope_digest
        FROM public.dentro_app_command_outbox WHERE message_id=%s''', (command_id,)).fetchone()


def queue_private_ingest(connection, token, csrf, handle):
    """Queue the live owner's verified upload and return the stored transfer envelope bytes."""
    with connection.transaction():
        ref, record = _pending_upload(connection, token, csrf, handle)
        if record.byte_count is None or record.byte_count > record.max_bytes:
            raise Denied
        saved = _saved_ingest(connection, record.command_id)
        sequence = saved[0] if saved is not None else _allocate_command(connection)
        # A different owner's enqueue can hold the lane while this session expires.
        identity(connection, token, csrf)
        _require_lane(connection)
        envelope, envelope_digest = _ingest_envelope(ref, record, sequence)
        if saved is not None:
            if saved[1:] != (envelope, envelope_digest):
                raise Conflict('The command differs from the committed envelope')
            return saved[1]
        connection.execute('''INSERT INTO public.dentro_app_command_outbox
            (sequence,message_id,envelope,envelope_digest) VALUES (%s,%s,%s,%s)''',
            (sequence, record.command_id, envelope, envelope_digest))
        return envelope


def observe_queued_ingest(connection, message):
    """Check the exact saved command and its current authority for a trusted service challenge."""
    validate_envelope(message)
    if message['kind'] != 'private_ingest':
        raise ContractError('Unsupported private authority observation')
    payload, command_id = message['payload'], uuid.UUID(message['message_id'])
    check(payload['owner_id'], UUID)
    ref = ObjectRef(uuid.UUID(payload['owner_id']), payload['object_id'],
                    payload['generation'], payload['authorization_revision'])
    envelope = canonical(message)
    expected = (message['sequence'], envelope, sha256(envelope).hexdigest())
    with connection.transaction():
        revision = _live_revision(connection, ref.owner_id)
        if _saved_ingest(connection, command_id) != expected:
            raise ContractError('Unknown committed ingest command')
        if revision != ref.authorization_revision:
            return 'denied'
        _require_lane(connection)
        try:
            record = _pending(connection, ref)
        except Denied:
            return 'denied'
        if (record.byte_count is None or record.byte_count > record.max_bytes
                or _ingest_envelope(ref, record, message['sequence']) != expected[1:]):
            raise ContractError('Ingest authority differs from the committed command')
        return 'authorized'


def revoke_authorization(connection, owner, expected_revision):
    """Advance private authorization locally under the account lock used by finalization."""
    _uuid4(owner)
    check(expected_revision, REV)
    with connection.transaction():
        updated = connection.execute('''UPDATE dentro_app_account
            SET authorization_revision=authorization_revision+1
            WHERE owner_id=%s AND disabled_at IS NULL AND authorization_revision=%s
              AND authorization_revision<%s RETURNING authorization_revision''',
            (owner, expected_revision, MAX_REVISION)).fetchone()
        if updated is None:
            raise Denied
        return updated[0]


def _apply_ready(connection, message, *, revalidate=None):
    payload = message['payload']
    try:
        owner = uuid.UUID(payload['owner_id'])
    except ValueError:
        return 'denied'
    if owner.version != 4 or str(owner) != payload['owner_id']:
        return 'denied'
    ref = ObjectRef(owner, payload['object_id'], payload['generation'], payload['authorization_revision'])
    if _live_revision(connection, owner) != ref.authorization_revision:
        return 'denied'
    latest = _latest(connection, owner, ref.object_id)
    if latest is None or ref.generation > latest:
        raise ContractError('Private completion has no authorized generation')
    if ref.generation < latest:
        return 'denied'
    record = _record(connection, ref)
    if record.authorization_revision != ref.authorization_revision or record.withdrawn:
        return 'denied'
    if (str(record.command_id), record.content_digest, record.byte_count) != (
        payload['command_id'], payload['content_digest'], payload['byte_count'],
    ):
        raise ContractError('Private completion does not match its staged intent')
    if record.ready_message_id is not None:
        return 'stale'
    if record.quota_state != 'dispatched':
        return 'denied'
    saved = _saved_ingest(connection, record.command_id)
    if saved is None:
        return 'denied'
    if saved[1:] != _ingest_envelope(ref, record, saved[0]):
        raise ContractError('Private completion differs from the committed ingest command')
    if revalidate is not None:
        revalidate()
    reconcile_terminal(connection, owner, record.handle, record.command_id, 'completed', record.byte_count)
    connection.execute('''UPDATE dentro_app_private_object SET ready_message_id=%s
        WHERE owner_id=%s AND object_id=%s AND generation=%s''',
        (message['message_id'], owner, ref.object_id, ref.generation))
    return 'applied'


def receive_ready(connection, message, verified_context, *, now, fail_before_commit=False):
    """Apply authenticated private_ready on a fresh idle connection."""
    validate_envelope(message)
    if message['kind'] != 'private_ready':
        raise ContractError('Unsupported private completion')
    # The transport must verify the credential before constructing this trusted context.
    authorize(message, verified_context, now)
    return commit_in_order(connection, message, _apply_ready, fail_before_commit=fail_before_commit)
