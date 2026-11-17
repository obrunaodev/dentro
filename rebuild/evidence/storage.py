"""Reuse B3's qualified SigV4 signer for bounded public-only object operations."""
from datetime import datetime, timezone
import hashlib
import http.client
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from rebuild.storage import verify as s3_auth
from rebuild.institutions.source import decode

MAX_OBJECT = 8 * 1024 * 1024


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

    def _request(self, method, checksum, raw=b''):
        path = f'/{self.bucket}/sha256/{checksum}'
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        extra = {'content-length': str(len(raw)), 'content-type': 'application/pdf'} if method == 'PUT' else None
        headers = s3_auth.signature(method, path, '', raw, self._credential, stamp, extra, authority=self._endpoint.netloc)
        transport = http.client.HTTPSConnection if self._endpoint.scheme == 'https' else http.client.HTTPConnection
        connection = transport(self._endpoint.hostname, self._endpoint.port, timeout=5)
        deadline = time.monotonic() + 10
        try:
            connection.request(method, path, raw, headers)
            response = connection.getresponse()
            chunks, size = [], 0
            while size <= MAX_OBJECT:
                if time.monotonic() >= deadline:
                    raise TimeoutError('Public storage response deadline exceeded')
                chunk = response.read1(min(65536, MAX_OBJECT + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            data = b''.join(chunks)
            if (len(data) > MAX_OBJECT or response.length not in (None, 0)
                    or response.getheader('Content-Encoding') not in (None, 'identity')):
                raise StorageError('Storage response exceeds the qualified byte/encoding limit')
            return response.status, data
        finally:
            connection.close()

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
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_OBJECT or not raw.startswith(b'%PDF-'):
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
