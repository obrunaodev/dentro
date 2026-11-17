"""Public HTTPS handoff transport with scope-checked redirect authority."""
from datetime import datetime, timezone
import time
from urllib.parse import urlsplit
from rebuild.blind.handoff_trust import canonical_url, edge_allowed
from rebuild.institutions.source import PublicHTTPS, digest


def _response_body(response, deadline, max_bytes):
    if response.getheader('Content-Encoding') not in (None, 'identity'):
        raise ValueError('Encoded source response rejected')
    medium = response.getheader('Content-Type', '').split(';')[0].strip().lower()
    if medium not in ('text/html', 'application/pdf'):
        raise ValueError('Unsupported handoff source medium')
    chunks, size = [], 0
    while size <= max_bytes:
        if time.monotonic() >= deadline:
            raise TimeoutError('Handoff response deadline exceeded')
        chunk = response.read1(min(65536, max_bytes + 1 - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    if not 0 < size <= max_bytes or response.length not in (None, 0):
        raise ValueError('Handoff response byte limit exceeded')
    return b''.join(chunks), medium


def scoped_fetcher(policy, *, connection_factory=PublicHTTPS, hop_fetcher=None):
    """Build a fetch boundary that checks each redirect before any destination request."""
    from rebuild.blind.handoff_trust import validate_policy
    validate_policy(policy)
    if not callable(connection_factory) or hop_fetcher is not None and not callable(hop_fetcher):
        raise ValueError('HTTPS connection factory required')
    def read(url, allowed, deadline, *, max_bytes):
        if allowed != [url] or type(max_bytes) is not int or not 1 <= max_bytes <= 3 * 1024 * 1024:
            raise ValueError('Exact initial URL and bounded response required')
        requested, hops, transfer_bytes = url, [], 0
        for _ in range(4):
            if url in [hop['url'] for hop in hops]:
                raise ValueError('Redirect loop')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Handoff deadline exceeded')
            parsed = urlsplit(url)
            if edge_allowed(policy, hops[-1]['url'] if hops else requested, url)['kind'] == 'restricted':
                raise ValueError('Restricted destination is listing-only')
            connection = None
            try:
                if hop_fetcher is None:
                    connection = connection_factory(parsed.hostname, timeout=min(10, remaining))
                    path = parsed.path + ('?' + parsed.query if parsed.query else '')
                    connection.request('GET', path, headers={'User-Agent': 'Dentro-handoff/1', 'Accept-Encoding': 'identity'})
                    response = connection.getresponse()
                else:
                    response = hop_fetcher(url, deadline, max_bytes=max_bytes - transfer_bytes)
                hops.append({'url': url, 'status': response.status})
                if response.status in (301, 302, 303, 307, 308):
                    transfer_bytes += getattr(response, 'transport_bytes', 0)
                    if transfer_bytes >= max_bytes:
                        raise ValueError('Redirect response byte limit exceeded')
                    location = response.getheader('Location')
                    if not location:
                        raise ValueError('Redirect location missing')
                    target = canonical_url(location, url)
                    if edge_allowed(policy, url, target)['kind'] == 'restricted':
                        raise ValueError('Restricted redirect destination is listing-only')
                    url = target
                    continue
                if response.status != 200:
                    raise ValueError('Official handoff source HTTP ' + str(response.status))
                raw, medium = _response_body(response, deadline, max_bytes - transfer_bytes)
                return {'requested_url': requested, 'url': url, 'hops': hops, 'raw': raw,
                        'sha256': digest(raw), 'content_type': medium, 'transport_bytes': transfer_bytes + len(raw),
                        'retrieved_at': datetime.now(timezone.utc).isoformat()}
            finally:
                if connection is not None:
                    connection.close()
        raise ValueError('Redirect hop limit exceeded')
    return read


def validate_hops(receipt, url, policy):
    """Verify a retained redirect chain under the same scope policy as live transport."""
    if not isinstance(receipt, dict):
        raise ValueError('Scoped source receipt required')
    hops = receipt.get('hops')
    if (receipt.get('requested_url') != url or not isinstance(hops, list) or not 1 <= len(hops) <= 4
            or any(not isinstance(hop, dict) or set(hop) != {'url', 'status'}
                   or not isinstance(hop['url'], str) or type(hop['status']) is not int for hop in hops)
            or hops[0]['url'] != url
            or hops[-1] != {'url': receipt.get('url'), 'status': 200}
            or len({hop['url'] for hop in hops}) != len(hops)):
        raise ValueError('Invalid scoped redirect receipt')
    for parent, child in zip(hops, hops[1:]):
        if parent['status'] not in (301, 302, 303, 307, 308):
            raise ValueError('Invalid redirect status')
        if edge_allowed(policy, parent['url'], child['url'])['kind'] == 'restricted':
            raise ValueError('Restricted redirect receipt rejected')
