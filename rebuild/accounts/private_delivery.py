"""Deliver exact private commands and events on their existing ordered lanes."""
from functools import partial
from uuid import UUID as Uuid, uuid4

from psycopg.types.json import Jsonb

from rebuild.catalog.delivery_outbox import commit_verified_ack, read_delivery_head
from rebuild.delivery.ordered_inbox import commit_in_order
from rebuild.catalog.wire import ACK, ENVELOPE, SCHEMAS, VERSION, validate_envelope
from rebuild.delivery.contract import ContractError, canonical, digest, load_wire

from rebuild.accounts import ingest_authority, private_ingest_receiver, private_transport
from rebuild.accounts import private_authority as authority
from rebuild.accounts.store import Denied
from rebuild.accounts.work_quota import reconcile_terminal

COMMAND_PATH = private_ingest_receiver.PATH
EVENT_PATH = '/transfer/v1/private-events'
EVENTS = ('private_ready', 'command_status')


def _event_schema(kind):
    return {**ENVELOPE, 'kind': ('enum', kind), 'payload': SCHEMAS[kind]}


def event_route(kind):
    """Return the exact allowed transfer path for a private event kind."""
    if kind not in EVENTS:
        raise ContractError('Unsupported private event')
    return EVENT_PATH + '/' + kind


def event(kind, payload, sequence):
    """Build the stable v1 envelope for an iaia event on the shared sequence."""
    message = {'schema_version': VERSION, 'message_id': str(uuid4()), 'kind': kind, 'payload': payload,
               'subject': 'iaia-transfer', 'audience': 'vps-transfer', 'stream': 'iaia-events',
               'sequence': sequence, 'payload_digest': digest(payload)}
    return validate_envelope(message)


def enqueue_event(connection, kind, payload):
    """Allocate and append to the shared iaia event lane inside a domain transaction."""
    sequence, = connection.execute('''INSERT INTO public.dentro_iaia_transfer_lane AS lane (stream,allocated)
        VALUES ('iaia-events',1) ON CONFLICT (stream) DO UPDATE SET allocated=lane.allocated+1
        RETURNING allocated''').fetchone()
    message = event(kind, payload, sequence)
    connection.execute('''INSERT INTO public.dentro_iaia_transfer_outbox
        (sequence,message_id,envelope,envelope_digest) VALUES (%s,%s,%s,%s)''',
        (sequence, message['message_id'], Jsonb(message), digest(message)))
    return message


def _verify_ack(transport, route, raw, request, message, purpose):
    receipt = private_transport.verify(route, raw, ACK, transport.key(purpose), request=request)
    if ((receipt['schema_version'], receipt['message_id'], receipt['receiver'], receipt['stream'],
         receipt['sequence'], receipt['envelope_digest']) !=
            (message['schema_version'], message['message_id'], message['audience'], message['stream'],
             message['sequence'], digest(message))):
        raise ContractError('Private ACK differs from the committed envelope')
    return receipt


def deliver_command(connect, transport):
    """Attempt the oldest unacknowledged VPS command and bind its authenticated receipt."""
    with connect() as connection:
        row = connection.execute('''SELECT sequence,envelope,envelope_digest FROM public.dentro_app_command_outbox
            WHERE ack IS NULL ORDER BY sequence LIMIT 1''').fetchone()
    if row is None:
        return False
    sequence, encoded, checksum = row
    message = validate_envelope(load_wire(encoded))
    if message['kind'] != 'private_ingest' or (sequence, encoded, checksum) != (
            message['sequence'], canonical(message), digest(message)):
        raise ContractError('Private command differs from the committed outbox')
    request = private_ingest_receiver.signed_delivery(message, transport.key('vps-command'))
    response = transport.peer.post(COMMAND_PATH, request)
    receipt = _verify_ack(transport, COMMAND_PATH, response, request, message, 'iaia-reply')
    with connect() as connection, connection.transaction():
        row = connection.execute('''SELECT envelope_digest,ack FROM public.dentro_app_command_outbox
            WHERE (sequence,message_id)=(%s,%s) FOR UPDATE''', (sequence, message['message_id'])).fetchone()
        if row is None or row[0] != checksum or (row[1] is not None and row[1] != receipt):
            raise ContractError('Private command receipt conflicts with stored state')
        if row[1] is None:
            connection.execute('''UPDATE public.dentro_app_command_outbox
                SET ack=%s,acknowledged_at=clock_timestamp() WHERE sequence=%s''', (Jsonb(receipt), sequence))
    return True


def receive_command(connect, transport, raw):
    """Commit one inbound iaia command and return a bound machine-signed ACK."""
    with connect() as connection:
        receipt = private_ingest_receiver.receive_private_ingest(
            connection, 'POST', COMMAND_PATH, raw, None, transport.key('vps-command'),
            transport.key('proof-challenge'), transport.key('proof-decision'), post_authority=transport.peer.post)
    return private_transport.sign(COMMAND_PATH, receipt, ACK, transport.key('iaia-reply'), request=raw)


def deliver_event(connect, transport):
    """Attempt one private event when it owns the oldest shared event sequence."""
    with connect() as connection:
        head = read_delivery_head(connection)
    if head['status'] != 'ready' or head['message']['kind'] not in EVENTS:
        return False
    message = head['message']
    kind = message['kind']
    route = event_route(kind)
    request = private_transport.sign(route, message, _event_schema(kind), transport.key('iaia-event'))
    response = transport.peer.post(route, request)
    receipt = _verify_ack(transport, route, response, request, message, 'vps-reply')
    with connect() as connection:
        commit_verified_ack(connection, receipt)
    return True


def _apply_failure(connection, message, *, revalidate):
    payload = message['payload']
    if payload['state'] != 'failed' or payload['reason'] not in ('budget', 'source_unavailable', 'revoked'):
        raise ContractError('Unsupported private failure')
    outbox = authority._saved_ingest(connection, Uuid(payload['command_id']))
    if outbox is None:
        raise ContractError('Unknown private failure command')
    command = validate_envelope(load_wire(outbox[1]))
    ref = reference(command['payload'])
    if command['kind'] != 'private_ingest' or digest(command) != outbox[2]:
        raise ContractError('Private failure differs from original command')
    if authority._live_revision(connection, ref.owner_id) != ref.authorization_revision:
        return 'denied'
    try:
        record = authority._pending(connection, ref)
    except Denied:
        return 'denied'
    if record.command_id != Uuid(payload['command_id']):
        raise ContractError('Private failure was bound to another command')
    revalidate()
    reconcile_terminal(connection, ref.owner_id, record.handle, record.command_id, 'failed', None)
    return 'applied'


def receive_event(connect, transport, kind, raw):
    """Consume one signed private event in order and authenticate its exact durable ACK."""
    path = event_route(kind)
    validation = partial(private_transport.verify, path, raw, _event_schema(kind), transport.key('iaia-event'))
    message = validate_envelope(validation())
    effect = partial(authority._apply_ready if kind == 'private_ready' else _apply_failure, revalidate=validation)
    with connect() as connection:
        receipt = commit_in_order(connection, message, effect, revalidate=validation)
    return private_transport.sign(path, receipt, ACK, transport.key('vps-reply'), request=raw)


def reference(payload):
    """Extract an exact UUIDv4 object reference from a verified private payload."""
    return authority.ObjectRef(Uuid(payload['owner_id']), payload['object_id'], payload['generation'],
                               payload['authorization_revision'])
