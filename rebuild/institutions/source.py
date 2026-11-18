"""Capture reviewed institution records without any database credential."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import http.client
import ipaddress
import json
from pathlib import Path
import re
import socket
import ssl
import sys
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
MAX_RESPONSE = 3 * 1024 * 1024
MAX_CAPTURE = 24 * 1024 * 1024
CAPTURE_SECONDS = 150


def canonical(value):
    """Serialize provenance deterministically without nonfinite JSON values."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def digest(raw):
    """Identify exact source bytes by SHA-256."""
    if not isinstance(raw, bytes):
        raise ValueError('Bytes required')
    return hashlib.sha256(raw).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def decode(raw):
    """Decode bounded external JSON, rejecting ambiguous object keys."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_CAPTURE:
        raise ValueError('Invalid JSON byte count')
    return json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))


def source_url(value):
    """Validate a reviewed HTTPS origin without credentials or alternate ports."""
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) <= 32 for c in value):
        raise ValueError('Invalid source URL')
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.fragment or parsed.port not in (None, 443)):
        raise ValueError('HTTPS public source required')
    try:
        ipaddress.ip_address(parsed.hostname)
    except ValueError:
        if ('.' not in parsed.hostname or parsed.hostname.endswith(('.local', '.localhost', '.localdomain', '.internal', '.invalid', '.test'))
                or not all(re.fullmatch(r'[A-Za-z0-9-]{1,63}', part) for part in parsed.hostname.split('.'))):
            raise ValueError('Public DNS source name required')
    else:
        raise ValueError('IP literal source rejected')
    return parsed


class PublicHTTPS(http.client.HTTPSConnection):
    """Pin TLS to a resolved public address while preserving hostname validation."""

    def __init__(self, *args, address_penalties=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.address_penalties = address_penalties if address_penalties is not None else {}
        self.endpoint = None
        self.alternative = False

    def connect(self):
        addresses = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            raise ValueError('Nonpublic source address rejected')
        address = min(addresses, key=lambda item: (self.address_penalties.get((self.host, item[4][0]), 0),
                                                    item[0] != socket.AF_INET))
        self.endpoint = (self.host, address[4][0])
        self.alternative = any(item[4][0] != self.endpoint[1] for item in addresses)
        transport = socket.create_connection(address[4][:2], self.timeout)
        try:
            self.sock = self._context.wrap_socket(transport, server_hostname=self.host)
        except (OSError, ssl.SSLError):
            transport.close()
            raise


def fetch(specification, deadline):
    """Fetch one exact reviewed origin with bounded bytes/time and no redirects."""
    if not isinstance(specification, dict) or not isinstance(deadline, (int, float)):
        raise ValueError('Source specification required')
    parsed = source_url(specification['url'])
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Institution capture deadline exceeded')
    connection = PublicHTTPS(parsed.hostname, timeout=min(10, remaining))
    try:
        path = parsed.path or '/'
        if parsed.query:
            path += '?' + parsed.query
        connection.request('GET', path, headers={'User-Agent': 'Dentro-institution-seeds/1',
                                                'Accept': 'application/json, text/html'})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError('Official record unavailable; no redirect or substitute accepted')
        if response.getheader('Content-Encoding') not in (None, 'identity'):
            raise ValueError('Encoded institution response rejected')
        content_type = response.getheader('Content-Type', '')
        if content_type.split(';')[0].strip().lower() not in ('text/html', 'application/json'):
            raise ValueError('Unexpected institution content type')
        chunks, size = [], 0
        while size <= MAX_RESPONSE:
            if time.monotonic() >= deadline:
                raise TimeoutError('Institution capture deadline exceeded')
            chunk = response.read1(min(65536, MAX_RESPONSE + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        raw = b''.join(chunks)
        if not raw or len(raw) > MAX_RESPONSE or response.length not in (None, 0):
            raise ValueError('Institution response byte limit exceeded')
        return {'source_key': specification['key'], 'url': specification['url'],
                'retrieved_at': datetime.now(timezone.utc).isoformat(), 'sha256': digest(raw),
                'raw_base64': base64.b64encode(raw).decode('ascii'), 'content_type': content_type,
                'etag': response.getheader('ETag'), 'last_modified': response.getheader('Last-Modified')}
    finally:
        connection.close()


def capture(registry):
    """Capture only the bounded source set in the reviewed seed registry."""
    if not isinstance(registry, dict) or not 1 <= len(registry['sources']) <= 30:
        raise ValueError('Invalid source registry')
    deadline = time.monotonic() + CAPTURE_SECONDS
    documents = [fetch(item, deadline) for item in registry['sources']]
    result = {'schema_version': 1, 'registry_sha256': digest(canonical(registry)), 'documents': documents}
    if len(canonical(result)) > MAX_CAPTURE:
        raise ValueError('Institution capture byte limit exceeded')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        registry = decode((ROOT / 'seeds.json').read_bytes())
        result = capture(registry)
        with args.destination.open('xb') as destination:
            destination.write(canonical(result))
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        print('Institution capture failed: reviewed public source rejected', file=sys.stderr)
        return 1
    print(f'PASS: captured {len(result["documents"])} institution evidence documents')
    return 0


if __name__ == '__main__':
    sys.exit(main())
