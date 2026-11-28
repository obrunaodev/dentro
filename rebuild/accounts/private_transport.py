"""Implement bounded private service transport and request-bound signed results."""
from contextlib import contextmanager
from functools import partial
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
import ssl
import time
from urllib.parse import urlsplit
from uuid import uuid4

from rebuild.transport.spool import CHUNK_BYTES, transfer_deadline
from rebuild.catalog.wire import VERSION
from rebuild.delivery.contract import DIGEST, UUID, ContractError, canonical, check

from rebuild.accounts import upload_capability as protocol
from rebuild.accounts.stage_attestation import _signed, _verify
from rebuild.accounts.store import Denied
from rebuild.accounts.upload_staging import MAX_ATTEMPT_SECONDS

RPC_TIMEOUT = 5
PDF_TIMEOUT = 24
PDF_BODY_TIMEOUT = 18
PDF_UPLOAD_PATH = '/transfer/v1/private-pdf/upload'
# The signed upload request is rechecked after preflight and the bounded body read.
PDF_UPLOAD_TIMEOUT = RPC_TIMEOUT + PDF_BODY_TIMEOUT + MAX_ATTEMPT_SECONDS + 2


def credential(directory, name):
    """Reload a rotated purpose-specific key without logging any secret content."""
    value = json.loads((directory / f'{name}.json').read_text())
    if (type(value) is not dict or set(value) != {'epoch', 'key'} or type(value['key']) is not str
            or not re.fullmatch(r'[0-9a-f]{64}', value['key'])):
        raise ValueError('Invalid private transfer credential')
    return value['epoch'], bytes.fromhex(value['key'])


def _schema(path, body):
    return {'schema_version': ('enum', VERSION), 'path': ('enum', path), 'nonce': UUID,
            'body': body, **protocol.TIMES}


def _domain(path, direction):
    return f'dentro:private-service:1:{direction}:{path}\0'.encode('ascii')


def _request_lifetime(path, request):
    return PDF_UPLOAD_TIMEOUT if path == PDF_UPLOAD_PATH and request is None else protocol.REQUEST_LIFETIME


def sign(path, body, schema, load, *, request=None):
    """Sign a bounded route and exact input or output body with fresh transport claims."""
    key = protocol._credential(load)
    now = protocol._now()
    claims = {'schema_version': VERSION, 'path': path, 'nonce': str(uuid4()), 'body': body,
              'credential_epoch': key[0], 'issued_at': now, 'expires_at': now + _request_lifetime(path, request)}
    if request is not None:
        claims['body'] = {'result': body, 'request_digest': sha256(request).hexdigest()}
        schema = {'result': schema, 'request_digest': DIGEST}
    return _signed(claims, _schema(path, schema), key, _domain(path, 'request' if request is None else 'response'))


def verify(path, raw, schema, load, *, request=None):
    """Verify the expected route, purpose, peer key, expiry and original request digest."""
    if request is not None:
        schema = {'result': schema, 'request_digest': DIGEST}
    claims = _verify(raw, _schema(path, schema), protocol._credential(load),
                     _domain(path, 'request' if request is None else 'response'), protocol._now(),
                     maximum=_request_lifetime(path, request))
    body = claims['body']
    if request is None:
        return body
    if body['request_digest'] != sha256(request).hexdigest():
        raise Denied
    return body['result']


class Peer:
    """Connect only to the configured private peer, with certificate validation by default."""

    def __init__(self, url, *, local=False, ca_file=None):
        parsed = urlsplit(url)
        if (parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.path not in ('', '/')
                or parsed.query or parsed.fragment or parsed.username is not None
                or (parsed.scheme == 'http' and not (local and parsed.hostname == '127.0.0.1'))):
            raise ValueError('Private transfer requires an explicit TLS peer')
        self._host, self._port = parsed.hostname, parsed.port
        self._tls = ssl.create_default_context(cafile=ca_file) if parsed.scheme == 'https' else None

    @contextmanager
    def exchange(self, path, payload, headers, timeout):
        """Bound connect, write and complete response read by a single deadline."""
        connection = (HTTPConnection(self._host, self._port, timeout=timeout) if self._tls is None
                      else HTTPSConnection(self._host, self._port, timeout=timeout, context=self._tls))
        deadline = time.monotonic() + timeout
        try:
            with transfer_deadline(connection, deadline) as remember_socket:
                connection.connect()
                remember_socket()
                connection.request('POST', path, payload, headers)
                with connection.getresponse() as response:
                    if response.status == 403:
                        raise Denied
                    if response.status != 200:
                        raise protocol.AuthorityUnavailable
                    yield response
                    if time.monotonic() >= deadline:
                        raise protocol.AuthorityUnavailable
        except (OSError, HTTPException):
            raise protocol.AuthorityUnavailable from None
        finally:
            connection.close()

    def post(self, path, raw):
        """Exchange one bounded canonical JSON request and exact framed response."""
        with self.exchange(path, raw, {'Content-Type': 'application/json'}, RPC_TIMEOUT) as response:
            length = framed_length(response, 'application/json', protocol.MAX_BODY)
            return response.read(length)


def framed_length(response, content_type, maximum):
    """Require a single framed, unencoded response with the exact expected media type."""
    headers = response.headers
    lengths = headers.get_all('Content-Length', [])
    if (headers.defects or headers.get_all('Content-Type') != [content_type] or len(lengths) != 1
            or not re.fullmatch(r'[1-9][0-9]{0,7}', lengths[0]) or int(lengths[0]) > maximum
            or any(name in headers for name in ('Transfer-Encoding', 'Content-Encoding', 'Content-Range', 'Trailer'))):
        raise protocol.AuthorityUnavailable
    return int(lengths[0])


def copy_verified(source, target, size, checksum):
    """Copy exact response bytes and independently match the expected count and digest."""
    hasher, left = sha256(), size
    while left:
        data = source.read(min(CHUNK_BYTES, left))
        if not data:
            raise protocol.AuthorityUnavailable
        target.write(data)
        hasher.update(data)
        left -= len(data)
    if hasher.hexdigest() != checksum:
        raise protocol.AuthorityUnavailable
    target.seek(0)


class Transport:
    """Read release-scoped peer configuration independently of database credentials."""

    def __init__(self):
        directory = Path(os.environ['PRIVATE_TRANSFER_CREDENTIAL_DIR'])
        if not directory.is_absolute() or not directory.is_dir():
            raise ValueError('Private credential directory required')
        self.directory = directory
        self.peer = Peer(os.environ['PRIVATE_TRANSFER_PEER'], local=os.environ.get('APP_MODE') == 'local',
                         ca_file=os.environ.get('PRIVATE_TRANSFER_CA_FILE'))

    def key(self, purpose):
        """Return a reloadable key for one fixed transport purpose."""
        return partial(credential, self.directory, purpose)
