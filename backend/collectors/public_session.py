"""Obtain short-lived anonymous portal tokens without storing them in evidence or configuration."""
import json
import threading
import time
from collections import OrderedDict
from urllib.error import HTTPError
from urllib.parse import urlsplit

from .protocols import field_at, permitted_listing

_tokens = OrderedDict()
_lock = threading.Lock()


def request_public(source, url, *, fetcher, headers=None, **options):
    """Use a configured anonymous session only on the exact token issuer's host."""
    if not isinstance(source, dict) or not isinstance(url, str) or not callable(fetcher):
        raise ValueError('Invalid public session request')
    user_agent = source['config'].get('request', {}).get('user_agent')
    # Portal-specific compatibility headers must not change requests to a linked organizer or CDN.
    if user_agent is not None and urlsplit(url).hostname == urlsplit(source['url']).hostname:
        headers = {**({} if headers is None else headers), 'User-Agent': user_agent}
    session = source['config'].get('public_session')
    if session is None or urlsplit(url).hostname != urlsplit(session['url']).hostname:
        return fetcher(url, **({'headers': headers} if headers is not None else {}), **options)
    if not permitted_listing(source, session['url']):
        raise ValueError('Public session endpoint is outside the source allowlist')
    for attempt in range(2):
        token = _public_token(session, fetcher, refresh=attempt == 1, permission=options.get('permission'))
        try:
            return fetcher(url, headers={**(headers or {}), 'Authorization': 'Bearer ' + token}, **options)
        except HTTPError as exc:
            if exc.code != 401 or attempt == 1:
                raise
            exc.close()


def _public_token(session, fetcher, refresh, permission=None):
    key = (session['url'], session['token_path'])
    with _lock:
        cached = _tokens.get(key)
        if cached is not None and not refresh and time.monotonic() - cached[0] < 300:
            _tokens.move_to_end(key)
            return cached[1]
    options = {'permission': permission} if permission is not None else {}
    body = fetcher(session['url'], data=b'{}', headers={'Content-Type': 'application/json'}, timeout=30, **options)
    token = field_at(json.loads(body), session['token_path'], required=True)
    if not isinstance(token, str) or not 1 <= len(token) <= 16384 or any(ord(char) < 33 or ord(char) > 126 for char in token):
        raise ValueError('Anonymous portal returned an invalid session token')
    with _lock:
        _tokens[key] = (time.monotonic(), token)
        _tokens.move_to_end(key)
        if len(_tokens) > 32:
            _tokens.popitem(last=False)
    return token
