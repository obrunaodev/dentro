"""Revalidate public GET responses without trusting URL identity as content identity."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request

FULL_CHECK_SECONDS = 86400


class _ResponseBody(bytes):
    def __new__(cls, body, evidence):
        instance = super().__new__(cls, body)
        instance.http_evidence = evidence
        return instance


def _location(url, headers):
    root = Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'http-cache'
    identity = json.dumps([url, sorted((key.lower(), value) for key, value in headers.items())])
    return root / (hashlib.sha256(identity.encode()).hexdigest() + '.json')


def _cached(path, limit):
    try:
        record = json.loads(path.read_text())
        if (not isinstance(record, dict) or record.get('schema') != 1
                or not isinstance(record.get('sha256'), str) or len(record['sha256']) != 64
                or any(char not in '0123456789abcdef' for char in record['sha256'])
                or not isinstance(record.get('full_checked_at'), (int, float))):
            return None
        root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE',
                    str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive')))
        body = (root / 'http' / record['sha256']).read_bytes()
        if (len(body) > limit or hashlib.sha256(body).hexdigest() != record['sha256']
                or body.startswith(b'%PDF-') and b'%%EOF' not in body[-16384:]):
            return None
        return record, body
    except (OSError, ValueError, TypeError):
        return None


def _save(path, record):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(record, stream)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_http_body(response, limit):
    """Reject truncated or unsolicited partial responses before they enter the cache."""
    if not callable(getattr(response, 'read', None)) or type(limit) is not int or limit < 1:
        raise ValueError('Invalid HTTP response reader')
    if response.headers.get('Content-Range') is not None or getattr(response, 'status', None) == 206:
        raise URLError('Unsolicited partial HTTP response')
    length = response.headers.get('Content-Length')
    if length is not None and (not isinstance(length, str) or not length.strip().isascii() or not length.strip().isdigit()):
        raise ValueError('Invalid HTTP Content-Length')
    if length is not None and int(length) > limit:
        raise ValueError('Source exceeded the download limit')
    body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError('Source exceeded the download limit')
    if length is not None and len(body) != int(length):
        raise URLError('Incomplete HTTP response body')
    if body.startswith(b'%PDF-') and b'%%EOF' not in body[-16384:]:
        raise URLError('Incomplete PDF response: end marker is missing')
    return body


def revalidated_get(opener, request, timeout, limit):
    """Use validators only with verified cached bytes, forcing a full GET at least daily."""
    if (not callable(getattr(opener, 'open', None)) or not isinstance(request, Request)
            or not isinstance(timeout, (int, float)) or timeout <= 0
            or type(limit) is not int or not 0 < limit <= 25 * 1024 * 1024):
        raise ValueError('Invalid conditional HTTP request')
    from .sources import archive_response
    headers = dict(request.header_items())
    sensitive = {'authorization', 'cookie', 'if-none-match', 'if-modified-since'}
    cacheable = request.get_method() == 'GET' and not sensitive.intersection(key.lower() for key in headers)
    path = _location(request.full_url, headers)
    cached = _cached(path, limit) if cacheable else None
    now = time.time()
    if cached and 0 <= now - cached[0]['full_checked_at'] < FULL_CHECK_SECONDS:
        for name, field in (('If-None-Match', 'etag'), ('If-Modified-Since', 'last_modified')):
            value = cached[0].get(field)
            if isinstance(value, str) and len(value) <= 1024 and not any(ord(char) < 32 for char in value):
                request.add_header(name, value)
    try:
        with opener.open(request, timeout=timeout) as response:
            body = read_http_body(response, limit)
            record = {'schema': 1, 'url': request.full_url, 'final_url': response.geturl(),
                      'status': response.status, 'checked_at': now, 'full_checked_at': now,
                      'etag': response.headers.get('ETag'), 'last_modified': response.headers.get('Last-Modified'),
                      'content_type': response.headers.get('Content-Type'), 'sha256': hashlib.sha256(body).hexdigest()}
            if not record['final_url'].startswith('https://'):
                raise ValueError('Source redirected away from HTTPS')
            if not cacheable or 'no-store' in response.headers.get('Cache-Control', '').lower() or response.headers.get('Vary') == '*' or response.headers.get('Set-Cookie'):
                if cacheable:
                    path.unlink(missing_ok=True)
                return _ResponseBody(body, record)
            archive_response('http', body, record['sha256'])
            _save(path, record)
            return _ResponseBody(body, record)
    except HTTPError as error:
        if error.code != 304 or cached is None or not request.has_header('If-none-match') and not request.has_header('If-modified-since'):
            raise
        error.close()
        record = {**cached[0], 'status': 304, 'checked_at': now}
        _save(path, record)
        return _ResponseBody(cached[1], record)
