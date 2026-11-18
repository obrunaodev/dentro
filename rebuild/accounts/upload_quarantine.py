"""Write only complete, authorized PDFs to one isolated quarantine fixture."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address
import os
from pathlib import Path
import re
from socket import socket
from tempfile import TemporaryFile
from threading import Lock
import time
import uuid

from rebuild.evidence.spool import CHUNK_BYTES, transfer_deadline
from rebuild.storage.verify import HOST, signature_for_digest
from wire import UUID, canonical, check, load_wire

from . import upload_capability as upload
from .quarantine_pdf import validate_spooled_pdf
from .store import Denied

BUCKETS = frozenset({'f42-private-owner-a', 'f42-private-owner-b'})
MAX_STAGES = 32
EMPTY_DIGEST = sha256(b'').hexdigest()


class QuarantineError(Exception):
    """S3 did not prove the exact pinned quarantine object."""


class StageConflict(Exception):
    """The fixture already pinned different bytes for this exact upload intent."""


@dataclass(frozen=True)
class _Stage:
    key: str
    size: int
    checksum: str


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Quarantine attempt deadline exceeded')
    return remaining


def _read_body(source, file, length, deadline):
    left = length
    hasher = sha256()
    while left:
        source.settimeout(_remaining(deadline))
        data = source.recv(min(left, CHUNK_BYTES))
        if not data:
            raise ValueError('Upload body ended before its declared length')
        file.write(data)
        hasher.update(data)
        left -= len(data)
    source.settimeout(_remaining(deadline))
    if source.recv(1):
        raise ValueError('Upload body exceeds its declared length')
    file.flush()
    return hasher.hexdigest()


def _chunks(file, deadline):
    file.seek(0)
    while True:
        _remaining(deadline)
        data = file.read(CHUNK_BYTES)
        if not data:
            return
        yield data


def _verify_read(response, stage, deadline):
    if (response.status != 200 or response.headers.get_all('Content-Length') != [str(stage.size)]
            or 'Transfer-Encoding' in response.headers or 'Content-Encoding' in response.headers):
        raise QuarantineError('Quarantine object is absent or has invalid framing')
    hasher, size = sha256(), 0
    while size < stage.size:
        _remaining(deadline)
        data = response.read1(min(CHUNK_BYTES, stage.size - size))
        if not data:
            break
        hasher.update(data)
        size += len(data)
    _remaining(deadline)
    if (size, hasher.hexdigest()) != (stage.size, stage.checksum):
        raise QuarantineError('Quarantine re-read differs from the pinned upload')


class FixtureQuarantine:
    """Own a bounded in-process fixture tracker and its private S3 upload attempts."""

    def __init__(self, owner_scopes, spool_root, s3_ip, vps_port, load_fixture, load_service, *, s3_port=8333):
        if (type(owner_scopes) is not dict or len(owner_scopes) != 2
                or any(type(scope) is not tuple or len(scope) != 2 or type(scope[0]) is not str
                       for scope in owner_scopes.values())
                or {scope[0] for scope in owner_scopes.values()} != BUCKETS):
            raise ValueError('Two isolated quarantine fixture buckets are required')
        self._owners = {}
        for owner, (bucket, credential) in owner_scopes.items():
            check(owner, UUID)
            if (type(credential) is not dict or set(credential) != {'accessKey', 'secretKey'}
                    or not all(type(value) is str and re.fullmatch(r'[a-f0-9]{24,64}', value)
                               for value in credential.values())):
                raise ValueError('Invalid private fixture storage credential')
            self._owners[owner] = (bucket, dict(credential))
        if any(len({auth[name] for _, auth in self._owners.values()}) != 2 for name in ('accessKey', 'secretKey')):
            raise ValueError('Distinct fixture storage credentials required')
        root = Path(spool_root)
        if not root.is_absolute() or root.is_symlink() or not root.is_dir():
            raise ValueError('An absolute fixture spool directory is required')
        stat = root.stat()
        if stat.st_mode & 0o077 or stat.st_uid != os.geteuid():
            raise ValueError('An owner-only fixture spool directory is required')
        address = IPv4Address(s3_ip)
        if not (address.is_private and not address.is_unspecified) or type(s3_port) is not int or not 1 <= s3_port <= 65535:
            raise ValueError('An isolated fixture S3 endpoint is required')
        self._root = root
        self._storage = (str(address), s3_port)
        self._vps_port, self._fixture_credential, self._service_credential = vps_port, load_fixture, load_service
        self._stages, self._lock = {}, Lock()

    def _authorize(self, capability, deadline):
        _remaining(deadline)
        path, _ = upload.IAIA
        request = upload.make_request(upload.IAIA, capability, self._fixture_credential)
        receipt = upload.iaia_preflight('POST', path, request, self._vps_port,
                                        self._fixture_credential, self._service_credential, deadline=deadline)
        upload.verify_receipt(upload.IAIA, request, receipt, self._fixture_credential)
        _remaining(deadline)

    def _pin(self, ref, size, checksum):
        with self._lock:
            stage = self._stages.get(ref)
            if stage is not None:
                if (stage.size, stage.checksum) != (size, checksum):
                    raise StageConflict
                return stage, False
            if len(self._stages) >= MAX_STAGES:
                raise QuarantineError('Fixture stage capacity exhausted')
            # Keep this pin even if a PUT is interrupted or its outcome is unknown.
            stage = _Stage('f42-quarantine/' + uuid.uuid4().hex, size, checksum)
            self._stages[ref] = stage
            return stage, True

    def _request(self, method, scope, stage, deadline, *, file=None):
        bucket, credential = scope
        path = '/' + bucket + '/' + stage.key
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        extra = None if file is None else {'content-length': str(stage.size), 'content-type': 'application/pdf',
                                           'if-none-match': '*'}
        headers = signature_for_digest(method, path, '', EMPTY_DIGEST if file is None else stage.checksum,
                                       credential, stamp, extra, authority=HOST)
        connection = HTTPConnection(*self._storage, timeout=_remaining(deadline))
        try:
            with transfer_deadline(connection, deadline) as remember_socket:
                connection.connect()
                remember_socket()
                body = None if file is None else _chunks(file, deadline)
                connection.request(method, path, body, headers)
                with connection.getresponse() as response:
                    _remaining(deadline)
                    if method == 'GET':
                        _verify_read(response, stage, deadline)
                    return response.status
        finally:
            connection.close()

    def _store_and_verify(self, scope, stage, fresh, file, deadline):
        if fresh:
            try:
                status = self._request('PUT', scope, stage, deadline, file=file)
            except (OSError, HTTPException):
                # A missing response may still represent a completed PUT. Only GET may follow.
                pass
            else:
                if status not in (200, 201, 204, 409, 412) and status < 500:
                    raise QuarantineError('Conditional quarantine PUT was rejected')
        try:
            self._request('GET', scope, stage, deadline)
        except (OSError, HTTPException) as exc:
            raise QuarantineError('Quarantine re-read could not be completed') from exc

    def accept(self, raw_capability, content_type, declared_size, source, *, timeout=12):
        """Take one dedicated body socket and return only an exact quarantine result."""
        if not isinstance(source, socket):
            raise ValueError('A dedicated fixture body socket is required')
        with source:
            if type(timeout) not in (int, float) or not 0 < timeout <= 15:
                raise ValueError('A bounded fixture attempt duration is required')
            deadline = time.monotonic() + timeout
            capability = _checked_capability(raw_capability)
            claims = capability['claims']
            if (content_type != 'application/pdf' or type(declared_size) is not int
                    or not 1 <= declared_size <= claims['max_bytes']):
                raise ValueError('Upload type or declared byte count is out of bounds')
            self._authorize(capability, deadline)
            scope = self._owners.get(claims['owner_id'])
            if scope is None:
                raise Denied
            ref = tuple(claims[key] for key in ('owner_id', 'object_id', 'generation', 'authorization_revision'))
            with TemporaryFile(mode='w+b', dir=self._root, prefix='f42-upload-') as file:
                checksum = _read_body(source, file, declared_size, deadline)
                validate_spooled_pdf(file, deadline)
                self._authorize(capability, deadline)
                stage, fresh = self._pin(ref, declared_size, checksum)
                self._store_and_verify(scope, stage, fresh, file, deadline)
                self._authorize(capability, deadline)
            return {'state': 'quarantined', 'byte_count': stage.size}


def _checked_capability(raw):
    if type(raw) is not bytes or len(raw) > upload.MAX_BODY:
        raise ValueError('Bounded signed capability bytes required')
    cap = load_wire(raw)
    check(cap, upload.SIGNED_CAPABILITY)
    if canonical(cap) != raw:
        raise ValueError('Canonical signed capability bytes required')
    return cap
