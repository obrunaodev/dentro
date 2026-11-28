"""Sign point-in-time VPS decisions about an already queued private ingest command."""
from hashlib import sha256
import uuid

from rebuild.catalog.wire import ENVELOPE, SCHEMAS, VERSION, validate_envelope
from rebuild.delivery.contract import DIGEST, REV, UUID, digest

from rebuild.accounts import upload_capability as protocol
from rebuild.accounts.private_authority import observe_queued_ingest
from rebuild.accounts.stage_attestation import _credentials, _database, _signed, _verify
from rebuild.accounts.store import Denied

PATH = '/fixture/v1/private-ingest/authority'
PURPOSE = 'private-ingest-authority'
CHALLENGE_DOMAIN = b'dentro:private-ingest-challenge:1\0'
DECISION_DOMAIN = b'dentro:private-ingest-decision:1\0'
COMMAND = {**ENVELOPE, 'kind': ('enum', 'private_ingest'),
           'payload': {**SCHEMAS['private_ingest'], 'owner_id': UUID}}
COMMON = {'schema_version': ('enum', VERSION), 'purpose': ('enum', PURPOSE), 'nonce': UUID, **protocol.TIMES}
CHALLENGE = {**COMMON, 'audience': ('enum', 'vps-private-ingest-authority'),
             'path': ('enum', PATH), 'method': ('enum', 'POST'), 'command': COMMAND}
DECISION = {**COMMON, 'audience': ('enum', 'iaia-private-ingest-authority'),
            'challenge_digest': DIGEST, 'message_id': UUID, 'sequence': REV, 'envelope_digest': DIGEST,
            'decision': ('enum', 'authorized', 'denied')}


def _binding(raw, request):
    message = request['command']
    return {'nonce': request['nonce'], 'expires_at': request['expires_at'],
            'challenge_digest': sha256(raw).hexdigest(), 'message_id': message['message_id'],
            'sequence': message['sequence'], 'envelope_digest': digest(message)}


def vps_ingest_decision(method, path, raw, connect, load_challenge, load_decision, *, clock=protocol._now):
    """Return a fresh signed decision for one exact VPS command on the fixture endpoint."""
    if (method, path) != ('POST', PATH):
        raise Denied
    challenge, _ = _credentials(load_challenge, load_decision)
    request = _verify(raw, CHALLENGE, challenge, CHALLENGE_DOMAIN, clock())
    with _database(connect, 'vps') as connection:
        outcome = observe_queued_ingest(connection, request['command'])
        challenge, decision = _credentials(load_challenge, load_decision)
        now = clock()
        _verify(raw, CHALLENGE, challenge, CHALLENGE_DOMAIN, now)
        claims = {**_binding(raw, request), 'schema_version': VERSION, 'purpose': PURPOSE,
                  'audience': 'iaia-private-ingest-authority', 'credential_epoch': decision[0],
                  'issued_at': now, 'decision': outcome}
        return _signed(claims, DECISION, decision, DECISION_DOMAIN)


def request_ingest_decision(message, vps_port, load_challenge, load_decision, *, clock=protocol._now,
                            post=None):
    """Obtain one signed decision over bounded loopback transport outside iaia locks."""
    if post is None and (type(vps_port) is not int or not 1 <= vps_port <= 65535):
        raise ValueError('A valid loopback VPS fixture port is required')
    validate_envelope(message)
    challenge, _ = _credentials(load_challenge, load_decision)
    now = clock()
    claims = {'schema_version': VERSION, 'purpose': PURPOSE, 'nonce': str(uuid.uuid4()),
              'issued_at': now, 'expires_at': now + protocol.REQUEST_LIFETIME,
              'credential_epoch': challenge[0], 'audience': 'vps-private-ingest-authority',
              'path': PATH, 'method': 'POST', 'command': message}
    raw = _signed(claims, CHALLENGE, challenge, CHALLENGE_DOMAIN)
    proof = protocol._post_fixture(vps_port, PATH, raw, None) if post is None else post(PATH, raw)
    return raw, proof


def verify_ingest_decision(message, exchange, load_challenge, load_decision, *, clock=protocol._now):
    """Verify both credentials and the positive or negative decision for this exact command."""
    raw, proof = exchange
    now = clock()
    challenge, decision = _credentials(load_challenge, load_decision)
    request = _verify(raw, CHALLENGE, challenge, CHALLENGE_DOMAIN, now)
    result = _verify(proof, DECISION, decision, DECISION_DOMAIN, now)
    if (request['command'] != message or result['issued_at'] < request['issued_at']
            or any(result[key] != value for key, value in _binding(raw, request).items())):
        raise Denied
    return result['decision']
