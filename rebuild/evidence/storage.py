"""Reuse B3's qualified SigV4 signer for bounded public-only object operations."""
from contextlib import nullcontext
from datetime import datetime, timezone
import hashlib
import http.client
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from rebuild.storage import sigv4 as s3_auth
from rebuild.institutions.source import decode
from rebuild.transport.spool import (
    MAX_PUBLIC_PDF_BYTES,
    MAX_REVIEWED_PDF_BYTES,
    PdfSpool,
    transfer_deadline,
    verify_stream,
)

MAX_OBJECT = MAX_REVIEWED_PDF_BYTES
MAX_PUBLIC_HTML_BYTES = 2 * 1024 * 1024


def bounded_html(raw):
    """Recognize complete-document HTML prefixes inside the qualified extraction size limit."""
    return (isinstance(raw, bytes) and 0 < len(raw) <= MAX_PUBLIC_HTML_BYTES
            and re.match(rb'\s*(?:<!doctype\s+html\b|<html[\s>])',
                         raw.removeprefix(b'\xef\xbb\xbf'), re.I) is not None)


class StorageError(Exception):
    """Storage cannot prove complete, authorized bytes for the expected content key."""


class PublicStorage:
    """Use one operator-configured S3 endpoint/bucket and a single scoped credential."""

    def __init__(self, credential_file, *, endpoint, bucket):
        if not isinstance(endpoint, str) or not isinstance(bucket, str):
            raise ValueError('Operator storage endpoint and bucket required')
        parsed = urlsplit(endpoint)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
                or endpoint != parsed.scheme + '://' + parsed.netloc or parsed.netloc.endswith(':')
                or not re.fullmatch(r'[A-Za-z0-9.-]{1,253}', parsed.hostname)
                or parsed.port is not None and not 1 <= parsed.port <= 65535
                or not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,61}[a-z0-9]', bucket)):
            raise ValueError('Invalid operator storage endpoint or bucket')
        if (not isinstance(credential_file, Path) or not credential_file.is_file()
                or not 0 < credential_file.stat().st_size <= 4096
                or credential_file.stat().st_mode & 0o077):
            raise ValueError('Owner-only public storage credential file required')
        value = decode(credential_file.read_bytes())
        if (type(value) is not dict or set(value) != {'accessKey', 'secretKey'}
                or not all(isinstance(item, str) and re.fullmatch(r'[a-f0-9]{24,64}', item) for item in value.values())):
            raise ValueError('Invalid public storage credential')
        self._credential = value
        self._endpoint, self._bucket = parsed, bucket

    @property
    def bucket(self):
        """Expose the configured bucket without permitting per-request namespace changes."""
        return self._bucket

    def _request(self, method, checksum, raw=b'', *, spool=None, expected_size=None, deadline=None, stored_media=None, destination=None):
        path = f'/{self.bucket}/sha256/{checksum}'
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        size = spool.size if spool is not None else len(raw)
        payload = spool.content_digest if spool is not None else hashlib.sha256(raw).hexdigest()
        extra = {'content-length': str(size), 'content-type': stored_media or 'application/pdf'} if method == 'PUT' else None
        headers = s3_auth.signature_for_digest(method, path, '', payload, self._credential, stamp, extra,
                                               authority=self._endpoint.netloc)
        transport = http.client.HTTPSConnection if self._endpoint.scheme == 'https' else http.client.HTTPConnection
        started = time.monotonic()
        deadline = started + 10 if deadline is None else min(deadline, started + 10)
        if deadline <= started:
            raise TimeoutError('Public storage request deadline exceeded')
        connection = transport(self._endpoint.hostname, self._endpoint.port, timeout=min(5, deadline - started))
        guard = transfer_deadline(connection, deadline) if method == 'GET' or spool is not None else nullcontext()
        with guard as remember_socket:
            try:
                return self._exchange(connection, path, method, checksum, raw, headers, spool, expected_size,
                                      deadline, remember_socket, destination)
            finally:
                connection.close()

    def _exchange(self, connection, path, method, checksum, raw, headers, spool, expected_size, deadline, remember_socket, destination):
        response = None
        try:
            connection.request(method, path, spool.chunks(deadline) if spool is not None else raw, headers)
            if remember_socket is not None:
                remember_socket()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Public storage response deadline exceeded')
                if connection.sock is not None:
                    connection.sock.settimeout(min(5, remaining))
            response = connection.getresponse()
            if destination is not None and response.status == 200:
                self._copy_verified(response, destination, expected_size, checksum, deadline)
                return 200, b''
            if expected_size is not None and response.status == 200:
                try:
                    verified = verify_stream(response, deadline, expected_size)
                except ValueError as error:
                    raise StorageError('Public object violates the verified PDF byte bounds') from error
                if verified != (expected_size, checksum):
                    raise StorageError('Public object differs from its expected length or digest')
                return response.status, b''
            limit = MAX_OBJECT if method == 'GET' and response.status == 200 else MAX_PUBLIC_PDF_BYTES
            chunks, size = [], 0
            while size <= limit:
                if time.monotonic() >= deadline:
                    raise TimeoutError('Public storage response deadline exceeded')
                chunk = response.read1(min(65536, limit + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            data = b''.join(chunks)
            if (len(data) > limit or response.length not in (None, 0)
                    or response.getheader('Content-Encoding') not in (None, 'identity')):
                raise StorageError('Storage response exceeds the qualified byte/encoding limit')
            return response.status, data
        finally:
            if response is not None:
                response.close()

    @staticmethod
    def _copy_verified(response, destination, size, checksum, deadline):
        if response.getheader('Content-Encoding') not in (None, 'identity'):
            raise StorageError('Encoded storage response')
        length = response.getheader('Content-Length')
        if length is not None and length != str(size):
            raise StorageError('Incorrect original length')
        remaining, hasher = size, hashlib.sha256()
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError('Original read exceeded deadline')
            chunk = response.read1(min(65536, remaining + 1))
            if not chunk:
                break
            if len(chunk) > remaining:
                raise StorageError('Original exceeded recorded size')
            remaining -= len(chunk)
            hasher.update(chunk)
            destination.write(chunk)
        if remaining or response.length not in (None, 0) or hasher.hexdigest() != checksum:
            raise StorageError('Original differs from the retained digest or length')
        destination.seek(0)

    def read_into(self, checksum, size, destination):
        """Copy a size- and digest-verified original to a caller-owned temporary file."""
        if (not isinstance(checksum, str) or not re.fullmatch(r'[0-9a-f]{64}', checksum)
                or type(size) is not int or not 1 <= size <= MAX_OBJECT):
            raise ValueError('Bounded original digest and recorded size required')
        try:
            status, _ = self._request('GET', checksum, expected_size=size, destination=destination)
        except http.client.HTTPException as error:
            raise StorageError('Incomplete original response') from error
        if status != 200:
            raise StorageError('Retained original is unavailable')

    def read(self, checksum):
        """Return exact digest-verified public bytes, or None only for an absent object."""
        if not isinstance(checksum, str) or not re.fullmatch(r'[a-f0-9]{64}', checksum):
            raise ValueError('Invalid content digest')
        status, raw = self._request('GET', checksum)
        if status == 404:
            return None
        if status != 200 or not raw or hashlib.sha256(raw).hexdigest() != checksum:
            raise StorageError('Public object is unavailable or differs from its content digest')
        return raw

    def ensure(self, raw):
        """Write only a computed digest key and require a full verified read before returning."""
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_PUBLIC_PDF_BYTES or not raw.startswith(b'%PDF-'):
            raise ValueError('Bounded acquired PDF bytes required')
        checksum = hashlib.sha256(raw).hexdigest()
        existing = self.read(checksum)
        if existing is not None:
            if existing != raw:
                raise StorageError('Existing content-addressed bytes differ')
            return {'content_digest': checksum, 'object_key': 'sha256/' + checksum, 'created': False}
        status, _ = self._request('PUT', checksum, raw)
        if status not in (200, 201, 204) or self.read(checksum) != raw:
            raise StorageError('Public upload did not become a complete verified object')
        return {'content_digest': checksum, 'object_key': 'sha256/' + checksum, 'created': True}

    def ensure_html(self, raw):
        """Retain inert official HTML bytes and verify the content-addressed readback."""
        if not bounded_html(raw):
            raise ValueError('Bounded acquired HTML bytes required')
        return self.ensure_opaque(raw)

    def ensure_opaque(self, raw):
        """Archive exact public source bytes under an opaque download media type."""
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_OBJECT:
            raise ValueError('Bounded acquired official bytes required')
        checksum = hashlib.sha256(raw).hexdigest()
        if self.read(checksum) is None:
            status, _ = self._request('PUT', checksum, raw, stored_media='application/octet-stream')
            if status not in (200, 201, 204) or self.read(checksum) != raw:
                raise StorageError('Public upload did not become a complete verified object')
        return checksum

    def verify(self, checksum, size, *, deadline=None):
        """Stream-check an exact configured public object; return false only if it is absent."""
        if (not isinstance(checksum, str) or not re.fullmatch(r'[0-9a-f]{64}', checksum)
                or type(size) is not int or not 1 <= size <= MAX_OBJECT):
            raise ValueError('Bounded public digest and verified length required')
        status, _ = self._request('GET', checksum, expected_size=size, deadline=deadline)
        if status == 404:
            return False
        if status != 200:
            raise StorageError('Public object is unavailable')
        return True

    def ensure_spooled(self, spool, *, deadline=None):
        """Upload one owned PDF stream and recover a lost response by actual re-verification."""
        if not isinstance(spool, PdfSpool):
            raise ValueError('Owned bounded PDF spool required')
        checksum, size = spool.content_digest, spool.size
        if self.verify(checksum, size, deadline=deadline):
            return False
        try:
            status, _ = self._request('PUT', checksum, spool=spool, deadline=deadline)
        except (OSError, http.client.HTTPException):
            if self.verify(checksum, size, deadline=deadline):
                return True
            raise
        if status not in (200, 201, 204) or not self.verify(checksum, size, deadline=deadline):
            raise StorageError('Public upload did not become a complete verified object')
        return True
