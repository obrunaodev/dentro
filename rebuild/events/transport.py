"""Bounded public HTTPS acquisition for reviewed event-route endpoints."""
from datetime import datetime, timezone
from http.client import IncompleteRead
import re
import time
from urllib.parse import urljoin
from rebuild.transport.http import PublicHTTPS
from rebuild.institutions.source import MAX_RESPONSE
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url


_REJECTED = re.compile(rb'<title>Request Rejected</title>.*?Your support ID is: *([0-9]{1,40})', re.S)


class EventUnavailable(ValueError):
    """The exact official endpoint returned an unavailable or unsupported transport response."""


def fetch(url, allowed, deadline, *, connection_factory=PublicHTTPS, max_bytes=MAX_RESPONSE, accept=None):
    """Fetch an approved endpoint and revalidate every supported redirect hop."""
    if not isinstance(allowed, list) or not 1 <= len(allowed) <= 30:
        raise ValueError('Finite approved endpoint list required')
    for endpoint in allowed:
        source_url(endpoint)
    if (not isinstance(deadline, (float, int)) or not callable(connection_factory)
            or type(max_bytes) is not int or not 1 <= max_bytes <= MAX_RESPONSE
            or accept not in (None,'*/*')):
        raise ValueError('Bounded transport required')
    requested, hops = url, []
    for _ in range(4):
        parsed = source_url(url)
        if url not in allowed or url in [hop['url'] for hop in hops]:
            raise ValueError('Untrusted or looping event endpoint')
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Event capture deadline exceeded')
        connection = connection_factory(parsed.hostname, timeout=min(10, remaining))
        try:
            path = parsed.path or '/'
            if parsed.query:
                path += '?' + parsed.query
            headers = {'User-Agent':'Dentro-event-route/1','Accept-Encoding':'identity'}
            if accept is not None:
                headers['Accept'] = accept
            connection.request('GET',path,headers=headers)
            response = connection.getresponse()
            hops.append({'url': url, 'status': response.status})
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader('Location')
                if not location:
                    raise ValueError('Redirect location missing')
                url = urljoin(url, location)
                source_url(url)
                continue
            if response.status != 200 or response.getheader('Content-Encoding') not in (None, 'identity'):
                raise EventUnavailable('Official event source unavailable or encoded')
            medium = response.getheader('Content-Type', '').split(';')[0].strip().lower()
            if medium not in ('application/pdf', 'text/html', 'application/json', 'application/javascript', 'text/javascript'):
                raise ValueError('Unsupported event source medium')
            chunks, size = [], 0
            while size <= max_bytes:
                if time.monotonic() >= deadline:
                    raise TimeoutError('Event capture deadline exceeded')
                try:
                    chunk = response.read1(min(65536, max_bytes + 1 - size))
                except IncompleteRead as error:
                    raise EventUnavailable('Official event response ended before completion') from error
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            raw = b''.join(chunks)
            if size <= max_bytes and response.length not in (None, 0):
                raise EventUnavailable('Official event response ended before completion')
            if not 0 < size <= max_bytes:
                raise ValueError('Event response byte limit exceeded')
            rejected = _REJECTED.search(raw) if medium == 'text/html' else None
            if rejected:
                # The official site's firewall answers 200 with this page; as content it would be held for good
                # under a parser error, as an unavailable source it is retried and names the real cause.
                raise EventUnavailable(f'Official source rejected the request (support ID {rejected[1].decode()})')
            return {'requested_url': requested, 'url': url, 'hops': hops, 'content_type': medium,
                    'retrieved_at': datetime.now(timezone.utc).isoformat(), 'sha256': digest(raw), 'raw': raw}
        finally:
            connection.close()
    raise ValueError('Event redirect limit exceeded')
