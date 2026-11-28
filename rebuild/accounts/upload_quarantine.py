"""Write only complete, authorized PDFs to one isolated quarantine fixture."""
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
from xml.etree import ElementTree

from rebuild.transport.spool import CHUNK_BYTES, transfer_deadline
from rebuild.storage.sigv4 import HOST, signature_for_digest
from rebuild.delivery.contract import UUID, canonical, check, load_wire

from rebuild.accounts import upload_capability as upload
from rebuild.accounts.quarantine_pdf import validate_spooled_pdf
from rebuild.accounts.store import Denied
from rebuild.accounts.upload_staging import MAX_ATTEMPT_SECONDS, DurableStageStore, Stage, StageConflict

BUCKETS = frozenset({'f42-private-owner-a', 'f42-private-owner-b'})
MAX_STAGES = 32
EMPTY_DIGEST = sha256(b'').hexdigest()
MAX_S3_ERROR = 4096
S3_XML_PROLOG = b'<?xml version="1.0" encoding="UTF-8"?>\n'
S3_ERROR_FIELDS = {'Code', 'Message', 'Resource', 'RequestId', 'Key', 'BucketName'}


class QuarantineError(Exception):
    """S3 did not prove the exact pinned quarantine object."""


class QuarantineAbsent(QuarantineError):
    """The scoped S3 re-read returned no object for the pin."""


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


def _scoped_no_such_key(response, path, deadline):
    headers = response.headers
    lengths, request_ids = headers.get_all('Content-Length', []), headers.get_all('X-Amz-Request-Id', [])
    if (headers.defects or headers.get_all('Content-Type') != ['application/xml']
            or any(name in headers for name in ('Transfer-Encoding', 'Content-Encoding', 'Content-Range', 'Trailer'))
            or len(lengths) != 1 or not re.fullmatch(r'[1-9][0-9]{0,3}', lengths[0])
            or int(lengths[0]) > MAX_S3_ERROR
            or len(request_ids) != 1 or not re.fullmatch(r'[A-Za-z0-9-]{1,128}', request_ids[0])):
        return False
    size = int(lengths[0])
    raw = response.read(size)
    _remaining(deadline)
    if len(raw) != size or not raw.startswith(S3_XML_PROLOG):
        return False
    # The pinned endpoint sends one UTF-8 error with scalar fields and no XML extensions.
    payload = raw[len(S3_XML_PROLOG):]
    if not payload.startswith(b'<Error>') or b'<!' in payload or b'<?' in payload:
        return False
    try:
        error = ElementTree.fromstring(payload.decode('utf-8'))
    except (ElementTree.ParseError, UnicodeError):
        return False
    if (error.tag != 'Error' or error.attrib or (error.text or '').strip()
            or len(error) != len(S3_ERROR_FIELDS) or {field.tag for field in error} != S3_ERROR_FIELDS
            or any(field.attrib or len(field) or not field.text or (field.tail or '').strip() for field in error)):
        return False
    _, bucket, key = path.split('/', 2)
    return tuple(error.findtext(name) for name in ('Code', 'Resource', 'BucketName', 'Key', 'RequestId')) == (
        'NoSuchKey', path, bucket, key, request_ids[0])


def _verify_read(response, stage, path, deadline, target=None):
    if response.status == 404 and _scoped_no_such_key(response, path, deadline):
        _remaining(deadline)
        raise QuarantineAbsent('No object was found for the quarantine pin')
    if (response.status != 200 or response.headers.get_all('Content-Length') != [str(stage.size)]
            or 'Transfer-Encoding' in response.headers or 'Content-Encoding' in response.headers):
        raise QuarantineError('Quarantine object has an unexpected response status or framing')
    hasher, size = sha256(), 0
    while size < stage.size:
        _remaining(deadline)
        data = response.read1(min(CHUNK_BYTES, stage.size - size))
        if not data:
            break
        hasher.update(data)
        size += len(data)
        if target is not None:
            target.write(data)
    _remaining(deadline)
    if (size, hasher.hexdigest()) != (stage.size, stage.checksum):
        raise QuarantineError('Quarantine re-read differs from the pinned upload')


def s3_request(address, method, scope, stage, deadline, *, file=None, target=None, prefix=''):
    """Operate on one exact immutable pin and verify any returned object bytes."""
    bucket, credential = scope
    path = '/' + bucket + '/' + prefix + stage.key
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    extra = None if file is None else {'content-length': str(stage.size), 'content-type': 'application/pdf',
                                       'if-none-match': '*'}
    headers = signature_for_digest(method, path, '', EMPTY_DIGEST if file is None else stage.checksum,
                                   credential, stamp, extra, authority=HOST)
    connection = HTTPConnection(*address, timeout=_remaining(deadline))
    try:
        with transfer_deadline(connection, deadline) as remember_socket:
            connection.connect()
            remember_socket()
            body = None if file is None else _chunks(file, deadline)
            connection.request(method, path, body, headers)
            with connection.getresponse() as response:
                _remaining(deadline)
                if method == 'GET':
                    _verify_read(response, stage, path, deadline, target)
                return response.status
    finally:
        connection.close()


def put_and_verify(request, scope, stage, fresh, file, deadline):
    """Confirm the exact pin even if the conditional write response was lost."""
    if fresh:
        try:
            status = request('PUT', scope, stage, deadline, file=file)
        except (OSError, HTTPException):
            # A missing response may still represent a completed PUT. Only GET may follow.
            pass
        else:
            if status not in (200, 201, 204, 409, 412) and status < 500:
                raise QuarantineError('Conditional quarantine PUT was rejected')
    try:
        request('GET', scope, stage, deadline)
    except (OSError, HTTPException):
        raise QuarantineError('Quarantine re-read could not be completed') from None


class FixtureQuarantine:
    """Own a bounded in-process fixture tracker and its private S3 upload attempts."""

    def __init__(self, owner_scopes, spool_root, s3_ip, vps_port, load_fixture, load_service, *,
                 s3_port=8333, reservations=None):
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
        if reservations is not None and type(reservations) is not DurableStageStore:
            raise ValueError('A durable iaia reservation store is required')
        self._reservations = reservations
        self._stages, self._lock = {}, Lock()

    def _authorize(self, capability, deadline):
        _remaining(deadline)
        path, _ = upload.IAIA
        request = upload.make_request(upload.IAIA, capability, self._fixture_credential)
        receipt = upload.iaia_preflight('POST', path, request, self._vps_port,
                                        self._fixture_credential, self._service_credential, deadline=deadline)
        verified = upload.verify_receipt(upload.IAIA, request, receipt, self._fixture_credential)
        _remaining(deadline)
        return min(deadline, time.monotonic() + (verified['expires_at'] - time.time()))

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
            stage = Stage('f42-quarantine/' + uuid.uuid4().hex, size, checksum)
            self._stages[ref] = stage
            return stage, True

    def _request(self, method, scope, stage, deadline, *, file=None):
        return s3_request(self._storage, method, scope, stage, deadline, file=file)

    def _store_and_verify(self, scope, stage, fresh, file, deadline):
        return put_and_verify(self._request, scope, stage, fresh, file, deadline)

    def _verify_stage(self, capability, ref, scope, stage, initial, file, deadline, claim_deadline):
        try:
            self._store_and_verify(scope, stage, initial, file, deadline)
        except QuarantineAbsent:
            if initial or self._reservations is None or not stage.can_retry:
                raise
            lease = self._reservations.claim_retry(ref, scope[0], stage, claim_deadline)
            if lease is None:
                raise
            # Recheck the lease after VPS authorization, which may have used part of its window.
            write_deadline = self._authorize(capability, deadline)
            lease_deadline = self._reservations.current_retry_deadline(ref, scope[0], lease, write_deadline)
            self._store_and_verify(scope, lease, True, file, min(write_deadline, lease_deadline))
            return lease, min(deadline, lease_deadline)
        return stage, None

    def accept(self, raw_capability, content_type, declared_size, source, *, timeout=12):
        """Take one dedicated body socket and return only an exact quarantine result."""
        if not isinstance(source, socket):
            raise ValueError('A dedicated fixture body socket is required')
        with source:
            if type(timeout) not in (int, float) or not 0 < timeout <= MAX_ATTEMPT_SECONDS:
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
                claim_deadline = self._authorize(capability, deadline)
                if self._reservations is None:
                    stage, fresh = self._pin(ref, declared_size, checksum)
                else:
                    stage, fresh = self._reservations.claim(ref, scope[0], declared_size, checksum, claim_deadline)
                    _remaining(claim_deadline)
                stage, lease_deadline = self._verify_stage(capability, ref, scope, stage, fresh, file,
                                                           deadline, claim_deadline)
                completion_deadline = deadline if lease_deadline is None else lease_deadline
                verified_deadline = self._authorize(capability, completion_deadline)
                if self._reservations is not None:
                    self._reservations.mark_quarantined(ref, scope[0], stage, verified_deadline,
                                                        retry_holder=lease_deadline is not None)
                    _remaining(verified_deadline)
            return {'state': 'quarantined', 'byte_count': stage.size}


def _checked_capability(raw):
    if type(raw) is not bytes or len(raw) > upload.MAX_BODY:
        raise ValueError('Bounded signed capability bytes required')
    cap = load_wire(raw)
    check(cap, upload.SIGNED_CAPABILITY)
    if canonical(cap) != raw:
        raise ValueError('Canonical signed capability bytes required')
    return cap
