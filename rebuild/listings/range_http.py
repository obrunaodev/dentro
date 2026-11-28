"""Retain bounded official HTTP evidence with a verifiable parent chain."""
from datetime import datetime, timezone
from functools import partial
import re
import time
from urllib.parse import urlsplit

from rebuild.core.urls import canonical_url
from rebuild.transport.bodies import retain
from rebuild.transport.http import MAX_RESPONSE, MIB, AlternateAddressTimeout, Response, SourceFailure, request
from rebuild.core.encoding import digest
from rebuild.listings import publisher_rules as rules
from rebuild.listings.range_retry_pages import RetryPages


MAX_SCOPE_BYTES = 384 * MIB
MAX_SCOPE_REQUESTS = 95
MAX_REQUEST_SECONDS = 45


def _one_request(url, method, body, headers, limit, deadline, *, contexts, idle_timeout=8, address_penalties=None, bounded_gzip=False):
    gzip_allowed, session_cookie = rules.request_options(url, method, headers, bounded_gzip)
    return request(url, method, body, headers, limit, deadline, contexts=contexts, idle_timeout=idle_timeout,
                   address_penalties=address_penalties, gzip_allowed=gzip_allowed, session_cookie=session_cookie)


class OfficialFetch:
    """Constrain a date scan to one reviewed root and its configured official hosts."""

    def __init__(self, root, profile, directory, deadline, *, cache=None, network=None, contexts=None):
        self.root = canonical_url(root)
        self.protocol = profile.get('protocol')
        self.ciga_reader = rules.Ciga().applies(self)
        self.ba_imap_reader = rules.BahiaImap().applies(self)
        self.hosts = frozenset(profile['hosts'])
        self.bearer_hosts = frozenset(profile.get('bearer_hosts', []))
        self.token_paths = frozenset(profile.get('token_paths', []))
        self.directory, self.deadline = directory, deadline
        penalties = {} if profile.get('resume_public_pages') else None
        self.network = network if network is not None else partial(_one_request, contexts=contexts or {},
                                                                   address_penalties=penalties)
        self.cache = {} if cache is None else cache
        self.seen, self.receipts = set(), []
        self.acquisitions = {}
        self.transferred, self.requests = 0, 0

    def _authorization(self, url, parent, method, body, headers):
        parsed = urlsplit(url)
        if parsed.hostname not in self.hosts or (url != self.root and parent not in self.seen):
            raise SourceFailure('unverified_source_edge')
        supplied = {key.lower(): value for key, value in (headers or {}).items()}
        for rule in rules.RULES:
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
            for rule in rules.RULES:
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
        # The anonymous portal login grants a capability. The TRF4 public search returns a chart of editions.
        public = method == 'GET' or any(rule.public_post(self, response.url) for rule in rules.RULES)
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
        for rule in rules.RULES:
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

    def _trf5_diary_exchange(self, *, phase, parent, body=None, cookie=None):
        # Keep publisher form state outside the generic request, cache and receipt paths.
        parents = {'landing': 'https://www.trf5.jus.br/', 'months': rules.TRF5_DIARY,
                   'list': rules.TRF5_DIARY_FORM, 'expand': rules.TRF5_DIARY_FORM, 'edition': rules.TRF5_DIARY_FORM}
        url = rules.TRF5_DIARY if phase == 'landing' else rules.TRF5_DIARY_FORM
        if (self.root != 'https://www.cnj.jus.br/poder-judiciario/tribunais/'
                         'tribunal-regional-federal-da-5a-regiao-trf5/'
                or parent != parents.get(phase) or parent not in self.seen
                or urlsplit(url).hostname not in self.hosts):
            raise SourceFailure('unverified_trf5_diary_edge')
        if phase == 'landing':
            if body is not None or cookie is not None:
                raise SourceFailure('unverified_trf5_diary_landing')
            method, headers = 'GET', {}
        else:
            if (type(body) is not bytes or not 0 < len(body) <= 8192
                    or not re.fullmatch(r'JSESSIONID=[A-Za-z0-9._-]{8,128}', cookie or '')):
                raise SourceFailure('unverified_trf5_diary_session')
            method = 'POST'
            headers = {'content-type': 'application/x-www-form-urlencoded', 'cookie': cookie}
        maximum = MAX_RESPONSE if phase == 'edition' else MIB
        now = time.monotonic()
        allowance = min(maximum, MAX_SCOPE_BYTES - self.transferred)
        if self.requests >= MAX_SCOPE_REQUESTS or allowance <= 0 or now >= self.deadline:
            raise SourceFailure('scope_budget_exhausted')
        self.requests += 1
        response = self.network(url, method, body, headers, allowance, min(self.deadline, now + 12))
        self.transferred += len(response.raw)
        if response.status != 200 or response.url != url:
            raise SourceFailure(f'trf5_diary_http_{response.status}')
        self.seen.add(url)
        return response

    def amm_mg_calendar(self, *, extra=None, body=None, cookie=None):
        """Submit the publisher calendar within its fresh anonymous session."""
        from rebuild.listings.source_amm_mg import CALENDAR_TOKEN, SESSION_COOKIE

        if self.root != rules.AMM_MG_HOME or urlsplit(rules.AMM_MG_HOME).hostname not in self.hosts:
            raise SourceFailure('unverified_amm_mg_calendar_root')
        url, parent, method, headers = rules.AMM_MG_HOME, None, 'GET', {}
        if extra is not None:
            form = (rb'calendar%5Bday%5D=(?:[1-9]|[12][0-9]|3[01])&calendar%5Bmonth%5D=(?:[1-9]|1[0-2])'
                    rb'&calendar%5Byear%5D=20[0-9]{2}&calendar%5B_token%5D=([A-Za-z0-9._-]{24,512})')
            token = re.fullmatch(form, body) if type(body) is bytes else None
            if (type(extra) is not bool or rules.AMM_MG_HOME not in self.seen
                    or not token or not CALENDAR_TOKEN.fullmatch(token[1].decode('ascii'))
                    or not SESSION_COOKIE.fullmatch(cookie or '')):
                raise SourceFailure('unverified_amm_mg_calendar_form')
            url, parent, method = rules.AMM_MG_CALENDAR + ('/extra' if extra else ''), rules.AMM_MG_HOME, 'POST'
            headers = {'content-type': 'application/x-www-form-urlencoded', 'cookie': cookie,
                       'x-requested-with': 'XMLHttpRequest', 'referer': rules.AMM_MG_HOME, 'accept': 'application/json'}
        elif body is not None or cookie is not None:
            raise SourceFailure('unverified_amm_mg_calendar_landing')
        response = self._fetch(url, parent, method, body, headers, MIB, 12, session=True)
        if response.status != 200 or response.url != url:
            raise SourceFailure(f'amm_mg_calendar_http_{response.status}')
        self.seen.add(url)
        return response

    def _fetch(self, url, parent, method, body, headers, limit, timeout, *, can_retry=True, session=False):
        resumable = isinstance(self.cache, RetryPages) and not session
        cache_key = (url, method, tuple(sorted(headers.items())), parent) if resumable else (url, method, 'authorization' in headers)
        for rule in rules.RULES:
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
        for rule in rules.RULES:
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
            for rule in rules.RULES:
                public_headers.update(rule.public_headers(self, response))
            self.cache[cache_key] = (blob, public_headers)
            if resumable:
                self.acquisitions[url] = (blob, public_headers)
            if replayable:
                self.receipts[-1]['replay_headers'] = public_headers
                self.receipts[-1]['replay_parent_digest'] = parent_digest
        return response
