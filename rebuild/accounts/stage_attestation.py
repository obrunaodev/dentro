"""Attest committed iaia quarantine metadata and bind it under the live VPS owner lock."""
from contextlib import contextmanager
from hashlib import sha256
import hmac
import uuid

import psycopg
from psycopg.pq import TransactionStatus
from rebuild.catalog.wire import OBJECT, VERSION
from rebuild.delivery.contract import DIGEST, ID, REV, UUID, canonical, check

from rebuild.accounts import upload_capability as protocol
from rebuild.accounts.private_authority import pending_upload, record_staged
from rebuild.accounts.store import Denied

PATH = '/fixture/v1/private-upload/attest'
PURPOSE = 'quarantine-stage-attestation'
CHALLENGE_DOMAIN = b'dentro:stage-attestation-challenge:1\0'
PROOF_DOMAIN = b'dentro:stage-attestation-proof:1\0'
IAIA_AUDIENCE, VPS_AUDIENCE = 'iaia-stage-attestation', 'vps-stage-attestation'
REF = {'owner_id': UUID, 'object_id': ID, 'generation': REV, 'authorization_revision': REV}
COMMON = {'schema_version': ('enum', VERSION), 'purpose': ('enum', PURPOSE), 'nonce': UUID,
          'ref': REF, 'command_id': UUID, **protocol.TIMES}
CHALLENGE = {**COMMON, 'audience': ('enum', IAIA_AUDIENCE), 'path': ('enum', PATH), 'method': ('enum', 'POST')}
PROOF = {**COMMON, 'audience': ('enum', VPS_AUDIENCE), 'challenge_digest': DIGEST,
         'disposition': ('enum', 'quarantine_verified'), 'content_digest': DIGEST, 'byte_count': OBJECT['byte_count']}


def _credentials(load_challenge, load_proof):
    challenge, proof = protocol._credential(load_challenge), protocol._credential(load_proof)
    if hmac.compare_digest(challenge[1], proof[1]):
        raise Denied
    return challenge, proof


def _signed(claims, schema, credential, domain):
    check(claims, schema)
    return canonical({'claims': claims, 'signature': protocol._sign(credential[1], domain, claims)})


def _verify(raw, schema, credential, domain, now, *, maximum=protocol.REQUEST_LIFETIME):
    signed = protocol._parse(raw, {'claims': schema, 'signature': DIGEST})
    claims = signed['claims']
    protocol._verify(signed['signature'], credential[1], domain, claims)
    if claims['credential_epoch'] != credential[0]:
        raise Denied
    protocol._fresh(claims, now, maximum)
    return claims


@contextmanager
def _database(connect, side):
    try:
        with connect() as connection:
            if (connection.info.transaction_status != TransactionStatus.IDLE
                    or (connection.info.dbname, connection.info.user) != (f'dentro_{side}', f'dentro_{side}_app')):
                raise Denied
            with connection.transaction():
                yield connection
    except psycopg.Error:
        raise protocol.AuthorityUnavailable from None


def _scope(intent):
    ref = intent.ref
    return {'owner_id': str(ref.owner_id), 'object_id': ref.object_id, 'generation': ref.generation,
            'authorization_revision': ref.authorization_revision}


def _challenge(intent, credential, now):
    claims = {'schema_version': VERSION, 'purpose': PURPOSE, 'nonce': str(uuid.uuid4()),
              'ref': _scope(intent), 'command_id': str(intent.command_id), 'issued_at': now,
              'expires_at': now + protocol.REQUEST_LIFETIME, 'credential_epoch': credential[0],
              'audience': IAIA_AUDIENCE, 'path': PATH, 'method': 'POST'}
    return _signed(claims, CHALLENGE, credential, CHALLENGE_DOMAIN)


def iaia_attest(method, path, raw, connect, load_challenge, load_proof, *, clock=protocol._now):
    """Sign the last verified bytes for an exact authenticated quarantine pin."""
    if method != 'POST' or path != PATH:
        raise Denied
    challenge, _ = _credentials(load_challenge, load_proof)
    claims = _verify(raw, CHALLENGE, challenge, CHALLENGE_DOMAIN, clock())
    ref = claims['ref']
    with _database(connect, 'iaia') as connection:
        connection.execute('SET TRANSACTION READ ONLY')
        connection.execute("SET LOCAL statement_timeout = '1s'")
        row = connection.execute('''SELECT byte_count,content_digest FROM public.dentro_iaia_upload_stage
            WHERE owner_id=%s AND object_id=%s AND generation=%s AND authorization_revision=%s
              AND state='quarantined' AND verified_at IS NOT NULL AND purged_at IS NULL''',
            tuple(ref[name] for name in REF)).fetchone()
    if row is None:
        raise Denied
    challenge, proof = _credentials(load_challenge, load_proof)
    now = clock()
    _verify(raw, CHALLENGE, challenge, CHALLENGE_DOMAIN, now)
    result = {'schema_version': VERSION, 'purpose': PURPOSE, 'nonce': claims['nonce'], 'ref': ref,
              'command_id': claims['command_id'], 'issued_at': now, 'expires_at': claims['expires_at'],
              'credential_epoch': proof[0], 'audience': VPS_AUDIENCE, 'challenge_digest': sha256(raw).hexdigest(),
              'disposition': 'quarantine_verified', 'byte_count': row[0], 'content_digest': row[1]}
    return _signed(result, PROOF, proof, PROOF_DOMAIN)


def _proof(raw_challenge, raw_proof, load_challenge, load_proof, now):
    challenge, proof = _credentials(load_challenge, load_proof)
    request = _verify(raw_challenge, CHALLENGE, challenge, CHALLENGE_DOMAIN, now)
    result = _verify(raw_proof, PROOF, proof, PROOF_DOMAIN, now)
    if (any(result[name] != request[name] for name in ('ref', 'command_id', 'nonce', 'expires_at'))
            or result['challenge_digest'] != sha256(raw_challenge).hexdigest()
            or result['issued_at'] < request['issued_at']):
        raise Denied
    return result


def attest_upload(connect, token, csrf, handle, iaia_port, load_challenge, load_proof, *, clock=protocol._now,
                  post=None, expected=None, finalize=None):
    """Obtain one private attestation and commit only the exact VPS upload metadata."""
    if post is None and (type(iaia_port) is not int or not 1 <= iaia_port <= 65535):
        raise ValueError('A valid loopback iaia fixture port is required')
    with _database(connect, 'vps') as connection:
        intent = pending_upload(connection, token, csrf, handle)
    challenge, _ = _credentials(load_challenge, load_proof)
    raw = _challenge(intent, challenge, clock())
    proof = protocol._post_fixture(iaia_port, PATH, raw, None) if post is None else post(PATH, raw)
    _proof(raw, proof, load_challenge, load_proof, clock())
    with _database(connect, 'vps') as connection:
        live = pending_upload(connection, token, csrf, handle)
        if live != intent:
            raise Denied
        result = _proof(raw, proof, load_challenge, load_proof, clock())
        if expected is not None and (result['content_digest'],result['byte_count']) != expected:
            raise Denied
        record_staged(connection, live.ref, live.command_id, result['content_digest'], result['byte_count'])
        if finalize is not None:
            finalize(connection, token, csrf, handle)
        protocol._fresh(result, clock(), protocol.REQUEST_LIFETIME)
    return {'state': 'quarantine_verified', 'byte_count': result['byte_count']}
