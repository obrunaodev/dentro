"""Capture bounded official IBGE responses without database credentials."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request

BASE = 'https://servicodados.ibge.gov.br/api/v1/localidades/'
MAX_RESPONSE = 8 * 1024 * 1024
MAX_SNAPSHOT = 24 * 1024 * 1024
CAPTURE_SECONDS = 180
REQUEST_TIMEOUT = 12
CLOCK_TOLERANCE_SECONDS = 30
ROOT = Path(__file__).resolve().parent


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Prevent official-source requests from following any redirect."""

    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def unique_object(pairs):
    """Reject ambiguous object keys at the external JSON boundary."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def decode(raw):
    """Decode bounded UTF-8 JSON, rejecting duplicate keys and nonfinite values."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_SNAPSHOT:
        raise ValueError('Invalid source byte count')
    return json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))


def canonical(value):
    """Encode a JSON value deterministically for snapshot identity."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def digest(raw):
    """Identify immutable source bytes with SHA-256."""
    if not isinstance(raw, bytes):
        raise ValueError('Digest input must be bytes')
    return hashlib.sha256(raw).hexdigest()


def fetch(path, deadline):
    """Fetch one official HTTPS response with one retry and bounded bytes/time."""
    if (not isinstance(path, str) or not isinstance(deadline, (float, int))
            or not re.fullmatch(r'(regioes|estados|municipios(?:\?view=nivelado)?|estados/[0-9]{2}/municipios\?view=nivelado)', path)):
        raise ValueError('Invalid fetch input')
    url = BASE + path
    for attempt in range(2):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('IBGE snapshot deadline exceeded')
        try:
            request = urllib.request.Request(url, headers={'Accept': 'application/json', 'User-Agent': 'Dentro-geography/1'})
            opener = urllib.request.build_opener(NoRedirect)
            with opener.open(request, timeout=min(REQUEST_TIMEOUT, remaining)) as response:
                if response.geturl() != url or response.status != 200:
                    raise ValueError('Unexpected IBGE response origin or status')
                if response.headers.get_content_type() != 'application/json':
                    raise ValueError('Unexpected IBGE content type')
                chunks, size = [], 0
                while size <= MAX_RESPONSE:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('IBGE snapshot deadline exceeded')
                    chunk = response.read1(min(65536, MAX_RESPONSE + 1 - size))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                raw = b''.join(chunks)
                if len(raw) > MAX_RESPONSE:
                    raise ValueError('IBGE response exceeds byte cap')
                rows = decode(raw)
                if not isinstance(rows, list) or not rows:
                    raise ValueError('IBGE response must be a nonempty array')
                return {'url': url, 'retrieved_at': datetime.now(timezone.utc).isoformat(),
                        'sha256': digest(raw), 'body': raw.decode('utf-8'),
                        'etag': response.headers.get('ETag'), 'last_modified': response.headers.get('Last-Modified')}
        except (OSError, urllib.error.URLError):
            if attempt:
                raise
            print('IBGE request failed; retrying once', file=sys.stderr)
    raise AssertionError('Unreachable retry state')


def capture():
    """Capture Brazil-wide data plus each source UF's independent membership."""
    deadline = time.monotonic() + CAPTURE_SECONDS
    documents = []
    for path in ('regioes', 'estados', 'municipios', 'municipios?view=nivelado'):
        documents.append(fetch(path, deadline))
        if len(canonical(documents)) > MAX_SNAPSHOT:
            raise ValueError('IBGE snapshot exceeds total byte cap')
    states = decode(documents[1]['body'].encode())
    codes = []
    for state in states:
        if not isinstance(state, dict) or type(state.get('id')) is not int or not 10 <= state['id'] <= 99:
            raise ValueError('Invalid source UF identity')
        codes.append(state['id'])
    if len(codes) != len(set(codes)) or len(codes) > 99:
        raise ValueError('Invalid source UF membership')
    for code in sorted(codes):
        documents.append(fetch(f'estados/{code}/municipios?view=nivelado', deadline))
        if len(canonical(documents)) > MAX_SNAPSHOT:
            raise ValueError('IBGE snapshot exceeds total byte cap')
    snapshot = {'schema_version': 1, 'documents': documents}
    if len(canonical(snapshot)) > MAX_SNAPSHOT:
        raise ValueError('IBGE snapshot exceeds total byte cap')
    return snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        snapshot = capture()
        with args.destination.open('xb') as destination:
            destination.write(canonical(snapshot))
    except (OSError, ValueError, urllib.error.URLError):
        print('IBGE capture failed: bounded official source rejected', file=sys.stderr)
        return 1
    print(f'PASS: captured {len(snapshot["documents"])} official IBGE responses')
    return 0


if __name__ == '__main__':
    sys.exit(main())
