"""Commit an inert iaia intent for the exact authenticated private upload command."""
from functools import partial
import hmac

from psycopg.pq import TransactionStatus
from rebuild.delivery.ordered_inbox import commit_in_order
from rebuild.catalog.wire import VERSION, validate_envelope
from rebuild.delivery.contract import ContractError

from rebuild.accounts import ingest_authority as authority, upload_capability as protocol
from rebuild.accounts.stage_attestation import _credentials, _signed, _verify
from rebuild.accounts.store import Denied

PATH = '/fixture/v1/private-ingest/deliver'
_DOMAIN = b'dentro:private-ingest-deliver:1\0'
_DELIVERY = {'schema_version': ('enum', VERSION), 'purpose': ('enum', 'private-ingest-deliver'),
             'method': ('enum', 'POST'), 'path': ('enum', PATH),
             'audience': ('enum', 'iaia-transfer'), 'command': authority.COMMAND, **protocol.TIMES}


class IngestHeld(ContractError):
    """An unresolved quarantine condition must leave this command unacknowledged."""


class _NeedsObservation(Exception):
    """Release the ordered transaction before consulting VPS authority."""


def signed_delivery(message, load_delivery, *, clock=protocol._now):
    """Sign an existing private ingest envelope for the machine-only fixture boundary."""
    validate_envelope(message)
    credential = protocol._credential(load_delivery)
    now = clock()
    claims = {'schema_version': VERSION, 'purpose': 'private-ingest-deliver', 'method': 'POST',
              'path': PATH, 'audience': 'iaia-transfer', 'command': message, 'credential_epoch': credential[0],
              'issued_at': now, 'expires_at': now + protocol.REQUEST_LIFETIME}
    return _signed(claims, _DELIVERY, credential, _DOMAIN)


def _delivery_message(raw, load_delivery, load_challenge, load_decision, clock):
    delivery = protocol._credential(load_delivery)
    proof_keys = _credentials(load_challenge, load_decision)
    if any(hmac.compare_digest(delivery[1], key) for _, key in proof_keys):
        raise Denied
    claims = _verify(raw, _DELIVERY, delivery, _DOMAIN, clock())
    return validate_envelope(claims['command'])


def _need_observation(connection, message):
    raise _NeedsObservation


def _verified_quarantine(connection, payload):
    scope = tuple(payload[key] for key in ('owner_id', 'object_id', 'generation', 'authorization_revision'))
    row = connection.execute('''SELECT stage.content_digest,stage.byte_count
        FROM public.dentro_iaia_upload_stage stage
        WHERE (stage.owner_id,stage.object_id,stage.generation,stage.authorization_revision)=(%s,%s,%s,%s)
          AND stage.state='quarantined' AND stage.verified_at IS NOT NULL AND stage.purged_at IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM public.dentro_iaia_upload_stage newer
              WHERE (newer.owner_id,newer.object_id)=(stage.owner_id,stage.object_id)
                AND (newer.generation,newer.authorization_revision)>(stage.generation,stage.authorization_revision))
        FOR SHARE OF stage''', scope).fetchone()
    if row != (payload['content_digest'], payload['byte_count']):
        raise IngestHeld('Verified quarantine differs from the command')
    return scope


def _apply_ingest(connection, message, *, revalidate, decision):
    if decision() == 'denied':
        return 'denied'
    payload = message['payload']
    scope = _verified_quarantine(connection, payload)
    # Neither credential nor VPS observation may expire while the stage row is locked.
    revalidate()
    decision()
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_private_ingest_intent
        (command_id,request_id,owner_id,object_id,generation,authorization_revision,content_digest,byte_count)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING RETURNING 1''',
        (message['message_id'], payload['request_id'], *scope, payload['content_digest'], payload['byte_count'])).fetchone()
    if inserted is None:
        raise IngestHeld('Private ingest conflicts with a committed intent')
    return 'applied'


def receive_private_ingest(connection, method, path, raw, vps_port, load_delivery, load_challenge, load_decision,
                           *, clock=protocol._now, fail_before_commit=False, post_authority=None):
    """Commit one signed ingest or replay its durable ACK on an idle iaia connection."""
    if (method, path) != ('POST', PATH):
        raise Denied
    if ((connection.info.dbname, connection.info.user) != ('dentro_iaia', 'dentro_iaia_app')
            or connection.info.transaction_status != TransactionStatus.IDLE):
        raise ValueError('An idle iaia app connection is required')
    revalidate = partial(_delivery_message, raw, load_delivery, load_challenge, load_decision, clock)
    message = revalidate()
    try:
        return commit_in_order(connection, message, _need_observation, revalidate=revalidate)
    except _NeedsObservation:
        pass
    exchange = authority.request_ingest_decision(message, vps_port, load_challenge, load_decision,
                                                 clock=clock, post=post_authority)
    decision = partial(authority.verify_ingest_decision, message, exchange, load_challenge, load_decision, clock=clock)
    decision()
    effect = partial(_apply_ingest, revalidate=revalidate, decision=decision)
    return commit_in_order(connection, message, effect, revalidate=revalidate, fail_before_commit=fail_before_commit)
