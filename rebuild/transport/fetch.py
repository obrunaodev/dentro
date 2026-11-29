"""Fetch public pages for one reviewed root: host and parent checks, request and byte budgets, caching and receipts.

Publisher-specific behavior comes only from the rules passed in; see rebuild/listings/publisher_rules.py.
"""
from datetime import datetime, timezone
from functools import partial
import time
from urllib.parse import urlsplit

from rebuild.core.encoding import digest
from rebuild.core.urls import canonical_url
from rebuild.transport.bodies import retain
from rebuild.transport.http import MAX_RESPONSE, MIB, AlternateAddressTimeout, Response, SourceFailure, request
from rebuild.transport.retry_pages import RetryPages

MAX_SCOPE_BYTES = 384 * MIB
MAX_SCOPE_REQUESTS = 95
MAX_REQUEST_SECONDS = 45


class Rule:
    """A publisher rule; each hook returns None (or False, or {}) when the rule has no opinion."""

    def authorize_first(self, fetch, url, parent, method, body, supplied):
        return None

    def authorize_post(self, fetch, url, parent, method, body, supplied):
        return None

    def public_post(self, fetch, url):
        return False

    def response_limit(self, fetch, url, parent, method, supplied):
        return None

    def request_limit(self, fetch):
        return None

    def cache_key(self, fetch, url, method, parent):
        return None

    def public_headers(self, fetch, response):
        return {}


class ScopedFetch:
    """Constrain a date scan to one reviewed root and its configured official hosts."""

    def __init__(self, root, profile, directory, deadline, *, cache=None, network=None, contexts=None, rules=()):
        self.root = canonical_url(root)
        self.protocol = profile.get('protocol')
        self.rules = tuple(rules)
        self.hosts = frozenset(profile['hosts'])
        self.bearer_hosts = frozenset(profile.get('bearer_hosts', []))
        self.token_paths = frozenset(profile.get('token_paths', []))
        self.directory, self.deadline = directory, deadline
        penalties = {} if profile.get('resume_public_pages') else None
        self.network = network if network is not None else self._default_network(contexts or {}, penalties)
        self.cache = {} if cache is None else cache
        self.seen, self.receipts = set(), []
        self.acquisitions = {}
        self.transferred, self.requests = 0, 0

    def _default_network(self, contexts, penalties):
        return partial(request, contexts=contexts, address_penalties=penalties)

    def _authorization(self, url, parent, method, body, headers):
        parsed = urlsplit(url)
        if parsed.hostname not in self.hosts or (url != self.root and parent not in self.seen):
            raise SourceFailure('unverified_source_edge')
        supplied = {key.lower(): value for key, value in (headers or {}).items()}
        for rule in self.rules:
            decided = rule.authorize_first(self, url, parent, method, body, supplied)
            if decided is not None:
                return decided
        if set(supplied) - {'authorization', 'content-type', 'accept', 'referer'}:
            raise SourceFailure('unexpected_request_header')
        if 'referer' in supplied and canonical_url(supplied['referer']) not in self.seen:
            raise SourceFailure('unverified_request_referer')
        if 'authorization' in supplied and parsed.hostname not in self.bearer_hosts:
            raise SourceFailure('unverified_bearer_destination')
        if method == 'POST':
            for rule in self.rules:
                decided = rule.authorize_post(self, url, parent, method, body, supplied)
                if decided is not None:
                    return decided
            if (parsed.hostname not in self.bearer_hosts or parsed.path not in self.token_paths or parsed.query
                    or type(body) is not bytes or len(body) > 2048 or 'authorization' in supplied):
                raise SourceFailure('unverified_token_request')
        elif method != 'GET' or body is not None:
            raise SourceFailure('unverified_request_method')
        return supplied

    def _record(self, response, parent, method, *, cached=False):
        # Rules name the POST responses that are public bodies, such as anonymous portal logins and search forms.
        public = method == 'GET' or any(rule.public_post(self, response.url) for rule in self.rules)
        body = retain(self.directory, response.raw) if public and response.raw else None
        self.receipts.append({'url': response.url, 'parent': parent, 'status': response.status,
                              'method': method, 'sha256': body, 'bytes': len(response.raw), 'cached': cached,
                              'retrieved_at': datetime.now(timezone.utc).isoformat()})
        return body

    def acquired(self, url):
        """Reuse already received exact public bytes without replaying an anonymous bearer."""
        url = canonical_url(url)
        if url not in self.seen:
            return None
        saved = self.acquisitions.get(url) or self.cache.get((url, 'GET', False)) or self.cache.get((url, 'GET', True))
        if saved is None:
            return None
        blob, headers = saved
        raw = (self.directory / blob).read_bytes()
        if digest(raw) != blob:
            raise RuntimeError('Retained range evidence bytes changed')
        return Response(url, raw, 200, headers)

    def __call__(self, url, *, parent=None, method='GET', body=None, headers=None, limit=3 * MIB, timeout=None):
        """Retain public bytes from one scoped request with an optional per-hop timeout in seconds."""
        url = canonical_url(url)
        parent = canonical_url(parent) if parent else None
        supplied = self._authorization(url, parent, method, body, headers)
        maximum, large_redirect = MAX_RESPONSE, None
        for rule in self.rules:
            found = rule.response_limit(self, url, parent, method, supplied)
            if found is not None:
                maximum, large_redirect = found[0], found[1] or large_redirect
        if type(limit) is not int or not 1 <= limit <= maximum:
            raise SourceFailure('invalid_response_budget')
        if timeout is not None and (type(timeout) is not int or not 1 <= timeout <= MAX_REQUEST_SECONDS):
            raise SourceFailure('invalid_request_timeout')
        for _ in range(4):
            result = self._fetch(url, parent, method, body, supplied, limit, timeout)
            if result.status == 200:
                self.seen.add(url)
                return result
            if result.status not in (301, 302, 303, 307, 308) or method == 'POST' or 'authorization' in supplied:
                raise SourceFailure(f'http_{result.status}')
            if not result.headers.get('location'):
                raise SourceFailure('redirect_location_missing')
            parent, url = url, canonical_url(result.headers['location'], url)
            self.seen.add(parent)
            self._authorization(url, parent, method, body, supplied)
            if limit > MAX_RESPONSE and url != large_redirect:
                raise SourceFailure('large_journal_pdf_redirected')
        raise SourceFailure('redirect_hop_limit')

    def form_exchange(self, url, method, body, headers, maximum, seconds):
        """Send one stateful publisher form request outside the cache and receipts, within the scope budget."""
        now = time.monotonic()
        allowance = min(maximum, MAX_SCOPE_BYTES - self.transferred)
        if self.requests >= MAX_SCOPE_REQUESTS or allowance <= 0 or now >= self.deadline:
            raise SourceFailure('scope_budget_exhausted')
        self.requests += 1
        response = self.network(url, method, body, headers, allowance, min(self.deadline, now + seconds))
        self.transferred += len(response.raw)
        return response

    def session_request(self, url, parent, method, body, headers, limit, timeout):
        """Request within a publisher session: recorded as a receipt, never served from or kept in the cache."""
        return self._fetch(url, parent, method, body, headers, limit, timeout, session=True)

    def _fetch(self, url, parent, method, body, headers, limit, timeout, *, can_retry=True, session=False):
        resumable = isinstance(self.cache, RetryPages) and not session
        cache_key = (url, method, tuple(sorted(headers.items())), parent) if resumable else (url, method, 'authorization' in headers)
        for rule in self.rules:
            cache_key = rule.cache_key(self, url, method, parent) or cache_key
        replayable = resumable and method == 'GET' and not headers
        parent_digest = self.acquisitions[parent][0] if parent in self.acquisitions else None
        capture = self.cache.captures.get((url, parent)) if replayable else None
        if capture and 'replay_parent_digest' in capture and capture['replay_parent_digest'] == parent_digest:
            path = self.directory / capture['sha256']
            if path.is_file() and not path.is_symlink():
                if capture['bytes'] > limit or path.stat().st_size > limit:
                    raise SourceFailure('response_byte_limit')
                raw = path.read_bytes()
                if len(raw) != capture['bytes'] or digest(raw) != capture['sha256']:
                    raise SourceFailure('retained_retry_page_changed')
                self.receipts.append(dict(capture, cached=True))
                self.acquisitions[url] = (capture['sha256'], capture['replay_headers'])
                return Response(url, raw, 200, capture['replay_headers'])
        if not session and method == 'GET' and cache_key in self.cache:
            blob, retained_headers = self.cache[cache_key]
            path = self.directory / blob
            if path.stat().st_size > limit:
                raise SourceFailure('response_byte_limit')
            raw = path.read_bytes()
            if digest(raw) != blob:
                raise RuntimeError('Retained range evidence bytes changed')
            response = Response(url, raw, 200, retained_headers)
            self._record(response, parent, method, cached=True)
            return response
        allowance = min(limit, MAX_SCOPE_BYTES - self.transferred)
        now = time.monotonic()
        request_limit = MAX_SCOPE_REQUESTS
        for rule in self.rules:
            budget = rule.request_limit(self)
            if budget is not None:
                request_limit = budget
                break
        if self.requests >= request_limit or allowance <= 0 or now >= self.deadline:
            raise SourceFailure('scope_budget_exhausted')
        options = {} if timeout is None else {'idle_timeout': timeout}
        deadline = min(self.deadline, now + (20 if timeout is None else timeout))
        self.requests += 1
        try:
            response = self.network(url, method, body, headers, allowance, deadline, **options)
        except SourceFailure as error:
            self.transferred += allowance
            self.receipts.append({'url': url, 'parent': parent, 'method': method, 'status': None,
                                  'error': str(error), 'cached': False})
            if can_retry and replayable and isinstance(error, AlternateAddressTimeout):
                return self._fetch(url, parent, method, body, headers, limit, timeout, can_retry=False)
            raise
        self.transferred += len(response.raw)
        blob = self._record(response, parent, method)
        if not session and method == 'GET' and response.status == 200 and blob:
            public_headers = {key: value for key, value in response.headers.items()
                              if key in ('content-type', 'content-length', 'content-encoding')}
            for rule in self.rules:
                public_headers.update(rule.public_headers(self, response))
            self.cache[cache_key] = (blob, public_headers)
            if resumable:
                self.acquisitions[url] = (blob, public_headers)
            if replayable:
                self.receipts[-1]['replay_headers'] = public_headers
                self.receipts[-1]['replay_parent_digest'] = parent_digest
        return response
