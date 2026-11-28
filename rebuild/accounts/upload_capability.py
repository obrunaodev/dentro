"""Issue and check a synthetic upload preflight through the live VPS authority."""
from contextlib import suppress
from hashlib import sha256
import hmac
from http.client import HTTPConnection, HTTPException
from socket import SHUT_RDWR
from threading import Timer
import time
import uuid

import psycopg
from rebuild.catalog.wire import VERSION
from rebuild.delivery.contract import DIGEST, ID, REV, UUID, ContractError, canonical, check, digest, load_wire

from rebuild.accounts.private_authority import ObjectRef, authorize_use, open_upload
from rebuild.accounts.store import Denied
from rebuild.accounts.work_quota import MAX_UPLOAD_BYTES

IAIA = ('/fixture/v1/private-upload/preflight', 'iaia-upload-fixture')
VPS = ('/fixture/v1/private-upload/introspect', 'vps-upload-authority')
MAX_BODY = 2048
MAX_LIFETIME = 300
REQUEST_LIFETIME = 10
VPS_TIMEOUT = 3
TIMES = {'issued_at': ('int', 0, REV[2]), 'expires_at': REV, 'credential_epoch': REV}
CAPABILITY = {
    'schema_version': ('enum', VERSION), 'capability_id': UUID, 'owner_id': UUID,
    'object_id': ID, 'generation': REV, 'authorization_revision': REV,
    'audience': ('enum', IAIA[1]), 'method': ('enum', 'upload'),
    'max_bytes': ('int', 1, MAX_UPLOAD_BYTES), **TIMES,
}
SIGNED_CAPABILITY = {'claims': CAPABILITY, 'signature': DIGEST}
CAP_DOMAIN = b'dentro:upload-capability:1\0'
REQUEST_DOMAIN = b'dentro:upload-preflight-request:1\0'
RECEIPT_DOMAIN = b'dentro:upload-preflight-receipt:1\0'


class AuthorityUnavailable(Exception):
    """The fixture failed to obtain a bounded response from its authority peer."""


def _now():
    return int(time.time())


def _credential(load):
    epoch, key = load()
    check(epoch, REV)
    if type(key) is not bytes or len(key) != 32:
        raise ValueError('A 32-byte upload credential is required')
    return epoch, key


def _sign(key, domain, claims):
    return hmac.new(key, domain + canonical(claims), sha256).hexdigest()


def _verify(signature, key, domain, claims):
    if not hmac.compare_digest(signature, _sign(key, domain, claims)):
        raise Denied


def _fresh(claims, now, maximum):
    issued, expires = claims['issued_at'], claims['expires_at']
    if not issued <= now < expires or expires - issued > maximum:
        raise Denied


def _parse(raw, schema):
    if type(raw) is not bytes or len(raw) > MAX_BODY:
        raise ContractError('Invalid fixture body size')
    value = load_wire(raw)
    check(value, schema)
    if canonical(value) != raw:
        raise ContractError('Canonical fixture JSON required')
    return value


def issue_upload(connect, token, csrf, handle, command_id, load_origin, *, clock=_now):
    """Return a VPS-signed upload assertion after the live reservation commits."""
    with connect() as connection, connection.transaction():
        intent = open_upload(connection, token, csrf, handle, command_id)
        epoch, key = _credential(load_origin)
        now = clock()
        ref = intent.ref
        claims = {'schema_version': VERSION, 'capability_id': str(uuid.uuid4()),
                  'owner_id': str(ref.owner_id), 'object_id': ref.object_id,
                  'generation': ref.generation, 'authorization_revision': ref.authorization_revision,
                  'audience': IAIA[1], 'method': 'upload', 'max_bytes': intent.max_bytes,
                  'issued_at': now, 'expires_at': now + MAX_LIFETIME, 'credential_epoch': epoch}
        check(claims, CAPABILITY)
    return {'claims': claims, 'signature': _sign(key, CAP_DOMAIN, claims)}


def _request_shape(endpoint):
    path, audience = endpoint
    return {'capability': SIGNED_CAPABILITY, 'signature': DIGEST, 'binding': {
        'schema_version': ('enum', VERSION), 'method': ('enum', 'POST'), 'path': ('enum', path),
        'audience': ('enum', audience), 'nonce': UUID, 'body_digest': DIGEST, **TIMES,
    }}


def make_request(endpoint, capability, load_service, *, clock=_now):
    """Sign a fresh request to either fixed fixture endpoint."""
    if endpoint not in (IAIA, VPS):
        raise ValueError('Unknown upload fixture endpoint')
    path, audience = endpoint
    check(capability, SIGNED_CAPABILITY)
    epoch, key = _credential(load_service)
    now = clock()
    binding = {'schema_version': VERSION, 'method': 'POST', 'path': path, 'audience': audience,
               'nonce': str(uuid.uuid4()), 'body_digest': digest(capability),
               'issued_at': now, 'expires_at': now + REQUEST_LIFETIME, 'credential_epoch': epoch}
    request = {'binding': binding, 'capability': capability,
               'signature': _sign(key, REQUEST_DOMAIN, binding)}
    check(request, _request_shape(endpoint))
    return canonical(request)


def _verify_request(request, credential, now):
    epoch, key = credential
    binding = request['binding']
    _verify(request['signature'], key, REQUEST_DOMAIN, binding)
    if binding['credential_epoch'] != epoch or binding['body_digest'] != digest(request['capability']):
        raise Denied
    _fresh(binding, now, REQUEST_LIFETIME)
    _fresh(request['capability']['claims'], now, MAX_LIFETIME)


def _accept_request(method, target, raw, endpoint, credential, now):
    if method != 'POST' or target != endpoint[0]:
        raise Denied
    request = _parse(raw, _request_shape(endpoint))
    _verify_request(request, credential, now)
    return request


def _receipt_claims(raw_request, request):
    binding = request['binding']
    return {'schema_version': VERSION, 'decision': 'upload-preflight', 'nonce': binding['nonce'],
            'audience': binding['audience'], 'request_digest': sha256(raw_request).hexdigest(),
            'credential_epoch': binding['credential_epoch'],
            'expires_at': min(binding['expires_at'], request['capability']['claims']['expires_at'])}


def _receipt(raw_request, request, credential):
    claims = _receipt_claims(raw_request, request)
    return canonical({'receipt': claims, 'signature': _sign(credential[1], RECEIPT_DOMAIN, claims)})


def verify_receipt(endpoint, raw_request, raw_receipt, load_service, *, clock=_now):
    """Accept only a signed, fresh observation for the exact pending fixture request."""
    if endpoint not in (IAIA, VPS):
        raise ValueError('Unknown upload fixture endpoint')
    request = _parse(raw_request, _request_shape(endpoint))
    expected = _receipt_claims(raw_request, request)
    schema = {'receipt': {'schema_version': ('enum', VERSION), 'decision': ('enum', 'upload-preflight'),
                         'audience': ('enum', endpoint[1]), 'nonce': UUID, 'request_digest': DIGEST,
                         'credential_epoch': REV, 'expires_at': REV}, 'signature': DIGEST}
    signed = _parse(raw_receipt, schema)
    credential = _credential(load_service)
    _verify_request(request, credential, clock())
    _verify(signed['signature'], credential[1], RECEIPT_DOMAIN, signed['receipt'])
    if signed['receipt'] != expected:
        raise Denied
    return signed['receipt']


def _verify_origin(request, origin, service):
    capability = request['capability']
    claims = capability['claims']
    if origin[0] != claims['credential_epoch'] or origin[1] == service[1]:
        raise Denied
    _verify(capability['signature'], origin[1], CAP_DOMAIN, claims)
    return ObjectRef(uuid.UUID(claims['owner_id']), claims['object_id'],
                     claims['generation'], claims['authorization_revision'])


def vps_preflight(method, target, raw, connect, load_origin, load_service, *, clock=_now):
    """Authenticate the gateway and consult the exact live upload grant on the VPS."""
    service = _credential(load_service)
    request = _accept_request(method, target, raw, VPS, service, clock())
    ref = _verify_origin(request, _credential(load_origin), service)
    try:
        with connect() as connection, connection.transaction():
            authorize_use(connection, ref, 'upload')
            # authorize_use may have waited on the owner. Keep its lock while
            # reloading credentials and checking both request and capability time.
            service = _credential(load_service)
            _verify_origin(request, _credential(load_origin), service)
            _verify_request(request, service, clock())
            receipt = _receipt(raw, request, service)
    except psycopg.Error as exc:
        raise AuthorityUnavailable from exc
    return receipt


def _interrupt(sock):
    # shutdown also interrupts reads through HTTPResponse's file wrapper.
    with suppress(OSError):
        sock.shutdown(SHUT_RDWR)


def _post_fixture(port, path, raw, deadline):
    started = time.monotonic()
    cutoff = started + VPS_TIMEOUT
    deadline = cutoff if deadline is None else min(deadline, cutoff)
    if deadline <= started:
        raise AuthorityUnavailable
    connection = HTTPConnection('127.0.0.1', port, timeout=deadline - started)
    timer = None
    try:
        connection.connect()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AuthorityUnavailable
        timer = Timer(remaining, _interrupt, (connection.sock,))
        timer.daemon = True
        timer.start()
        connection.request('POST', path, raw, {'Content-Type': 'application/json'})
        with connection.getresponse() as response:
            if response.status == 403:
                raise Denied
            lengths = response.headers.get_all('Content-Length', [])
            if (response.status != 200 or response.headers.get_all('Content-Type', []) != ['application/json']
                    or response.headers.defects or len(lengths) != 1
                    or any(name in response.headers for name in ('Transfer-Encoding', 'Content-Encoding', 'Content-Range', 'Trailer'))
                    or not lengths[0].isascii() or not lengths[0].isdecimal()
                    or len(lengths[0]) > 4 or not 1 <= int(lengths[0]) <= MAX_BODY):
                raise AuthorityUnavailable
            body = response.read()
            if time.monotonic() >= deadline:
                raise AuthorityUnavailable
            return body
    except (HTTPException, OSError):
        raise AuthorityUnavailable from None
    finally:
        if timer is not None:
            timer.cancel()
        connection.close()


def iaia_preflight(method, target, raw, vps_port, load_fixture, load_service, *, clock=_now, deadline=None):
    """Authenticate the iaia fixture call and require a fresh VPS upload observation."""
    if type(vps_port) is not int or not 1 <= vps_port <= 65535:
        raise ValueError('A valid loopback VPS fixture port is required')
    fixture = _credential(load_fixture)
    request = _accept_request(method, target, raw, IAIA, fixture, clock())
    if fixture[1] == _credential(load_service)[1]:
        raise Denied
    outgoing = make_request(VPS, request['capability'], load_service, clock=clock)
    response = _post_fixture(vps_port, VPS[0], outgoing, deadline)
    try:
        verify_receipt(VPS, outgoing, response, load_service, clock=clock)
    except (ContractError, Denied) as exc:
        raise AuthorityUnavailable from exc
    fixture = _credential(load_fixture)
    _verify_request(request, fixture, clock())
    return _receipt(raw, request, fixture)
