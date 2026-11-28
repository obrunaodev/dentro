"""Index one private command at a time under fresh exact VPS authorization."""
from tempfile import TemporaryFile
import time

from rebuild.catalog.wire import VERSION, validate_envelope
from rebuild.delivery.contract import digest

from rebuild.accounts import ingest_authority, private_delivery, private_pdf_index, upload_capability as protocol
from rebuild.accounts.private_gateway import reference_tuple, require_command_lane
from rebuild.accounts.store import Denied
from rebuild.accounts.upload_quarantine import QuarantineAbsent
from rebuild.accounts.upload_staging import MAX_ATTEMPT_SECONDS

_PENDING = '''SELECT inbox.sequence,i.command_id,i.request_id,i.owner_id,i.object_id,i.generation,
    i.authorization_revision,i.content_digest,i.byte_count FROM public.dentro_iaia_private_ingest_intent i
    JOIN public.dentro_iaia_command_inbox inbox ON inbox.message_id=i.command_id
    JOIN public.dentro_iaia_upload_stage stage USING (owner_id,object_id,generation,authorization_revision)
    LEFT JOIN public.dentro_iaia_private_document_result result ON result.command_id=i.command_id
    WHERE result.command_id IS NULL AND stage.purged_at IS NULL'''


def _command(row):
    sequence, command_id, request_id, owner, object_id, generation, revision, checksum, size = row
    payload = {'owner_id': str(owner), 'object_id': object_id, 'generation': generation,
               'authorization_revision': revision, 'content_digest': checksum, 'byte_count': size,
               'request_id': str(request_id)}
    return validate_envelope({'schema_version': VERSION, 'message_id': str(command_id), 'kind': 'private_ingest',
                              'subject': 'vps-transfer', 'audience': 'iaia-transfer', 'stream': 'vps-commands',
                              'sequence': sequence, 'payload': payload, 'payload_digest': digest(payload)})


def _authorized(message, transport):
    challenge, decision = transport.key('proof-challenge'), transport.key('proof-decision')
    proof = ingest_authority.request_ingest_decision(message, None, challenge, decision, post=transport.peer.post)
    if ingest_authority.verify_ingest_decision(message, proof, challenge, decision) != 'authorized':
        raise Denied


def _read_index(gateway, ref, stage, message):
    deadline = time.monotonic() + MAX_ATTEMPT_SECONDS
    with TemporaryFile() as file:
        gateway.request(ref)('GET', gateway.scope, stage, deadline, target=file)
        _authorized(message, gateway.transport)
        return private_pdf_index.read_pages(file, deadline)


def _commit(connection, gateway, message, ref, pages, reason):
    command_id = message['message_id']
    payload = {key: value for key, value in message['payload'].items() if key != 'request_id'}
    with connection.transaction():
        if reason is None:
            event = private_delivery.enqueue_event(connection, 'private_ready', {**payload, 'command_id': command_id})
        else:
            event = private_delivery.enqueue_event(connection, 'command_status',
                                                  {'command_id': command_id, 'state': 'failed', 'reason': reason})
        connection.execute('''INSERT INTO public.dentro_iaia_private_document_result(command_id,event_id,state)
            VALUES (%s,%s,%s)''', (command_id, event['message_id'], 'ready' if reason is None else 'failed'))
        if pages:
            with connection.cursor() as cursor:
                cursor.executemany('''INSERT INTO public.dentro_iaia_private_document_page
                    (command_id,page_number,text_content) VALUES (%s,%s,%s)''',
                    [(command_id, number, text) for number, text in pages])
        if reason is not None:
            connection.execute('''UPDATE public.dentro_iaia_upload_stage SET purged_at=clock_timestamp()
                WHERE (owner_id,object_id,generation,authorization_revision)=(%s,%s,%s,%s)''', reference_tuple(ref))
        # Recheck after waiting for the shared event lane and immediately before committing the result.
        require_command_lane(connection)
        _authorized(message, gateway.transport)


def _process(gateway, message):
    payload = message['payload']
    ref = private_delivery.reference(payload)
    with gateway.lock_owner(ref) as connection:
        if not connection.execute(_PENDING + ' AND i.command_id=%s', (message['message_id'],)).fetchone():
            return False
        require_command_lane(connection)
        _authorized(message, gateway.transport)
        stage = gateway.stage(connection, payload, verified=True)
        if stage is None:
            return False
        pages, reason = [], None
        try:
            pages = _read_index(gateway, ref, stage, message)
        except QuarantineAbsent:
            reason = 'source_unavailable'
        except private_pdf_index.PdfIndexError:
            _authorized(message, gateway.transport)
            gateway.discard(ref, stage)
            reason = 'budget'
        _commit(connection, gateway, message, ref, pages, reason)
    return True


def process_next(gateway, *, after=0):
    """Check pending work in bounded sequence batches without blocking later owners."""
    with gateway.connect() as connection:
        rows = connection.execute(_PENDING + ' AND inbox.sequence>%s ORDER BY inbox.sequence LIMIT 24',
                                  (after,)).fetchall()
    for row in rows:
        try:
            if _process(gateway, _command(row)):
                return row[0]
        except (Denied, protocol.AuthorityUnavailable):
            continue
    return rows[-1][0] if rows else 0
