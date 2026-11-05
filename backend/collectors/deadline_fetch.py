"""Bound public HTTP work in a disposable process, including DNS and slow responses."""
import base64
import json
import math
import os
import signal
import subprocess
import sys
import tempfile
from http.cookiejar import Cookie, CookieJar
from pathlib import Path
from urllib.error import HTTPError, URLError

from .http_cache import _ResponseBody
from .sources import AUXILIARY_LIMIT, LIMIT, PDF_LIMIT


def fetch(url, data=None, headers=None, timeout=30, limit=LIMIT, permission=None, cookie_jar=None):
    """Apply shared host admission when called by an ingestion worker."""
    from .request_deadline import public_request_control
    control = public_request_control.get()
    options = {'data': data, 'headers': headers, 'timeout': timeout, 'limit': limit,
               'permission': permission, 'cookie_jar': cookie_jar}
    if control is None:
        return _fetch(url, **options)
    with control.request(url, timeout):
        return _fetch(url, **options)


def _fetch(url, data=None, headers=None, timeout=30, limit=LIMIT, permission=None, cookie_jar=None):
    """Fetch public bytes under a wall-clock deadline without inheriting database credentials."""
    if (not isinstance(url, str) or not 1 <= len(url) <= 16384
            or type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 120
            or type(limit) is not int or limit not in (AUXILIARY_LIMIT, LIMIT, PDF_LIMIT) or data is not None and not isinstance(data, bytes)
            or data is not None and len(data) > LIMIT):
        raise ValueError('Invalid bounded HTTP request')
    if headers is not None and (not isinstance(headers, dict) or len(headers) > 64
            or any(not isinstance(key, str) or not isinstance(value, str) or len(key) > 256 or len(value) > 32768
                   for key, value in headers.items())):
        raise ValueError('Invalid bounded HTTP headers')
    if cookie_jar is not None and not isinstance(cookie_jar, CookieJar):
        raise ValueError('Invalid anonymous cookie jar')
    request = {'url': url, 'data': base64.b64encode(data).decode() if data is not None else None,
               'headers': headers, 'timeout': timeout, 'limit': limit, 'permission': permission,
               'cookies': _cookies(cookie_jar) if cookie_jar is not None else None}
    with tempfile.TemporaryDirectory(prefix='dentro-public-request-') as directory:
        root = Path(directory)
        (root / 'request.json').write_text(json.dumps(request, allow_nan=False))
        _execute([sys.executable, '-m', 'collectors.deadline_fetch', str(root)], timeout)
        return _read_result(root, url, limit, cookie_jar)


def _execute(command, timeout):
    # Inherit public transport configuration, exclude database/model credentials,
    # and mask GPU visibility independently of the parent worker's environment.
    allowed = {'PATH', 'PYTHONPATH', 'LANG', 'LC_ALL', 'SSL_CERT_FILE', 'SSL_CERT_DIR',
               'DENTRO_DATA_DIR', 'DENTRO_SOURCE_ARCHIVE', 'DENTRO_DOWNLOAD_RESERVE_BYTES',
               'DENTRO_TLS_INTERMEDIATES', 'DENTRO_CRAWLER_USER_AGENT', 'DENTRO_BROWSER_URL'}
    environment = {key: value for key, value in os.environ.items() if key in allowed}
    environment.update(PYTHONDONTWRITEBYTECODE='1', CUDA_VISIBLE_DEVICES='', NVIDIA_VISIBLE_DEVICES='void')
    process = subprocess.Popen(command, env=environment, start_new_session=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _signal_group(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        _signal_group(process.pid, signal.SIGKILL)
        process.wait()
        raise URLError('Public request exceeded its total deadline') from None
    if code != 0:
        raise URLError('Public request process failed before returning a bounded result')


def _signal_group(pid, value):
    try:
        os.killpg(pid, value)
    except ProcessLookupError:
        # A request can exit between the deadline check and this process-group signal.
        pass


def _read_result(root, url, limit, jar):
    metadata = root / 'result.json'
    if not metadata.is_file() or metadata.stat().st_size > 1048576:
        raise URLError('Public request returned invalid result metadata')
    result = json.loads(metadata.read_text())
    if not isinstance(result, dict) or not isinstance(result.get('kind'), str):
        raise URLError('Public request returned an invalid result')
    if jar is not None:
        _restore_cookies(jar, result.get('cookies'))
    if result['kind'] == 'http_error':
        if type(result.get('code')) is not int or not 100 <= result['code'] <= 599 or not isinstance(result.get('headers'), dict):
            raise URLError('Public request returned an invalid HTTP failure')
        raise HTTPError(url, result['code'], str(result.get('message', 'HTTP request failed')), result['headers'], None)
    if result['kind'] != 'success':
        message = result.get('message')
        if not isinstance(message, str) or len(message) > 2048:
            raise URLError('Public request returned an invalid failure')
        if result['kind'] == 'validation_error':
            raise ValueError(message)
        raise URLError(message)
    path = root / 'body'
    if not path.is_file() or not 0 <= path.stat().st_size <= limit or not isinstance(result.get('http_evidence'), dict):
        raise URLError('Public request returned an invalid bounded body')
    with path.open('rb') as stream:
        body = stream.read(limit + 1)
    if len(body) > limit:
        raise URLError('Public request body exceeded its limit')
    value = _ResponseBody(body, result['http_evidence'])
    if 'browser_evidence' in result:
        if not isinstance(result['browser_evidence'], dict):
            raise URLError('Public request returned invalid browser evidence')
        value.browser_evidence = result['browser_evidence']
    return value


def _cookies(jar):
    cookies = []
    for value in jar:
        fields = {key: item for key, item in vars(value).items() if key != '_rest'}
        cookies.append({**fields, 'rest': value._rest})
    if len(cookies) > 64 or len(json.dumps(cookies, allow_nan=False).encode()) > 524288:
        raise ValueError('Anonymous cookies exceeded their bounded session limit')
    return cookies


def _restore_cookies(jar, cookies):
    if not isinstance(cookies, list) or len(cookies) > 64:
        raise ValueError('Invalid bounded anonymous cookies')
    values = []
    for fields in cookies:
        if not isinstance(fields, dict) or not isinstance(fields.get('name'), str) or not isinstance(fields.get('domain'), str):
            raise ValueError('Invalid anonymous cookie fields')
        try:
            values.append(Cookie(**fields))
        except (TypeError, ValueError) as error:
            raise ValueError('Invalid anonymous cookie attributes') from error
    jar.clear()
    for value in values:
        jar.set_cookie(value)


def _child(root):
    from .sources import fetch as request
    options = json.loads((root / 'request.json').read_text())
    cookies = options.pop('cookies')
    jar = None if cookies is None else CookieJar()
    if jar is not None:
        _restore_cookies(jar, cookies)
        options['cookie_jar'] = jar
    if options['data'] is not None:
        options['data'] = base64.b64decode(options['data'], validate=True)
    try:
        body = request(**options)
        (root / 'body').write_bytes(body)
        result = {'kind': 'success', 'http_evidence': dict(getattr(body, 'http_evidence', {}))}
        if hasattr(body, 'browser_evidence'):
            result['browser_evidence'] = body.browser_evidence
    except HTTPError as error:
        result = {'kind': 'http_error', 'code': error.code, 'message': str(error)[:2048], 'headers': dict(error.headers)}
        error.close()
    except ValueError as error:
        result = {'kind': 'validation_error', 'message': str(error)[:2048]}
    except (OSError, URLError) as error:
        result = {'kind': 'network_error', 'message': str(error)[:2048]}
    if jar is not None:
        result['cookies'] = _cookies(jar)
    (root / 'result.json').write_text(json.dumps(result, allow_nan=False))


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('One private request directory is required')
    _child(Path(sys.argv[1]))
