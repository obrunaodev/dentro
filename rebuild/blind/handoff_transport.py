"""Public HTTPS handoff transport with scope-checked redirect authority."""
from datetime import datetime, timezone
from contextlib import ExitStack
import time
from urllib.parse import urljoin, urlsplit
from rebuild.blind.handoff_trust import edge_allowed, scope_for
from rebuild.core.urls import canonical_url
from rebuild.blind.handoff_pdf_limits import HTML_BYTES, REVIEWED_PDF_SCOPES
from rebuild.evidence.spool import MAX_PUBLIC_PDF_BYTES, MAX_REVIEWED_PDF_BYTES, spool_pdf, transfer_deadline
from rebuild.institutions.source import PublicHTTPS
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url


MAX_HTTP_HOPS = 4
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
DIRECT_RECEIPT = 'Direct source receipt required; redirects are unsupported'


def _navigation_url(url, *, base=None):
    if not isinstance(url, str):
        raise ValueError('Navigation URL string required')
    path = urlsplit(url).path
    # Origin path handling can turn aliases into a narrower scope than literal matching finds.
    if any(marker in path for marker in ('%', '//', ';')):
        raise ValueError('Navigation redirect path has ambiguous syntax')
    return source_url(urljoin(base, url) if base is not None else url)


def _check_redirect(policy, parent, child, redirects):
    if redirects == 'direct':
        raise ValueError(DIRECT_RECEIPT)
    navigation = _navigation_url(child) if redirects == 'navigation' else None
    target_scope = edge_allowed(policy, parent, child)
    if target_scope['kind'] == 'restricted':
        raise ValueError('Restricted redirect destination is listing-only')
    if navigation is not None and (canonical_url(child) != child
            or target_scope != scope_for(policy, parent) or navigation.query != urlsplit(parent).query):
        raise ValueError('Navigation redirects must preserve the reviewed source scope and query')


def _redirect_location(policy, url, location, redirects):
    if not location:
        raise ValueError('Redirect location missing')
    if redirects == 'navigation':
        if any(ord(character) <= 32 or ord(character) == 127 for character in location):
            raise ValueError('Invalid navigation redirect location')
        # Validate the literal server location before printed-link normalization can upgrade HTTP.
        _navigation_url(location, base=url)
    target = canonical_url(location, url)
    _check_redirect(policy, url, target, redirects)
    return target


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
    def read(url, allowed, deadline, *, max_bytes, stream_pdf=False, redirects='scoped'):
        cap = HTML_BYTES
        if stream_pdf:
            cap = MAX_PUBLIC_PDF_BYTES
            if (type(max_bytes) is int and max_bytes > cap and redirects == 'direct'
                    and scope_for(policy, url)['kind'] in REVIEWED_PDF_SCOPES):
                cap = MAX_REVIEWED_PDF_BYTES
        if (allowed != [url] or type(max_bytes) is not int or not 1 <= max_bytes <= cap
                or type(stream_pdf) is not bool or stream_pdf and hop_fetcher is not None
                or redirects not in ('scoped', 'navigation', 'direct')):
            raise ValueError('Exact initial URL and bounded response required')
        if redirects == 'navigation':
            _navigation_url(url)
        requested, hops, transfer_bytes = url, [], 0
        for _ in range(MAX_HTTP_HOPS):
            if url in [hop['url'] for hop in hops]:
                raise ValueError('Redirect loop')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Handoff deadline exceeded')
            parsed = urlsplit(url)
            if edge_allowed(policy, hops[-1]['url'] if hops else requested, url)['kind'] == 'restricted':
                raise ValueError('Restricted destination is listing-only')
            connection = None
            resources = ExitStack()
            try:
                if hop_fetcher is None:
                    connection = connection_factory(parsed.hostname, timeout=min(10, remaining))
                    remember_socket = resources.enter_context(transfer_deadline(connection, deadline)) if stream_pdf else None
                    path = parsed.path + ('?' + parsed.query if parsed.query else '')
                    connection.request('GET', path, headers={'User-Agent': 'Dentro-handoff/1', 'Accept-Encoding': 'identity'})
                    if remember_socket is not None:
                        remember_socket()
                    response = connection.getresponse()
                    resources.callback(response.close)
                else:
                    response = hop_fetcher(url, deadline, max_bytes=max_bytes - transfer_bytes)
                hops.append({'url': url, 'status': response.status})
                if response.status in REDIRECT_STATUSES:
                    transfer_bytes += getattr(response, 'transport_bytes', 0)
                    if transfer_bytes >= max_bytes:
                        raise ValueError('Redirect response byte limit exceeded')
                    url = _redirect_location(policy, url, response.getheader('Location'), redirects)
                    continue
                if response.status != 200:
                    raise ValueError('Official handoff source HTTP ' + str(response.status))
                if redirects == 'navigation' and len(hops) > 1:
                    medium = response.getheader('Content-Type', '').split(';')[0].strip().lower()
                    if medium != 'text/html':
                        raise ValueError('Redirected navigation requires HTML')
                receipt = {'requested_url': requested, 'url': url, 'hops': hops}
                allowance = max_bytes - transfer_bytes
                if stream_pdf and response.getheader('Content-Type', '').split(';')[0].strip().lower() == 'application/pdf':
                    spool = spool_pdf(response, deadline, allowance)
                    return {**receipt, 'pdf_spool': spool, 'sha256': spool.content_digest, 'content_type': 'application/pdf',
                            'transport_bytes': transfer_bytes + spool.size, 'retrieved_at': datetime.now(timezone.utc).isoformat()}
                raw, medium = _response_body(response, deadline, min(HTML_BYTES, allowance))
                if medium == 'text/html' and redirects == 'direct':
                    content_type = response.getheader('Content-Type')
                    if not 0 < len(content_type) <= 256 or any(not 32 <= ord(c) < 127 and c != '\t' for c in content_type):
                        raise ValueError('Bounded literal HTML Content-Type required')
                    receipt['http_content_type'] = content_type
                return {**receipt, 'raw': raw, 'sha256': digest(raw), 'content_type': medium,
                        'transport_bytes': transfer_bytes + len(raw), 'retrieved_at': datetime.now(timezone.utc).isoformat()}
            finally:
                resources.close()
                if connection is not None:
                    connection.close()
        raise ValueError('Redirect hop limit exceeded')
    return read


def validate_hops(receipt, url, policy, *, redirects='scoped'):
    """Verify a retained redirect chain under the same scope policy as live transport."""
    if not isinstance(receipt, dict):
        raise ValueError('Scoped source receipt required')
    hops = receipt.get('hops')
    if (redirects not in ('scoped', 'navigation', 'direct') or receipt.get('requested_url') != url
            or not isinstance(hops, list) or not 1 <= len(hops) <= MAX_HTTP_HOPS
            or any(not isinstance(hop, dict) or set(hop) != {'url', 'status'}
                   or not isinstance(hop['url'], str) or type(hop['status']) is not int for hop in hops)
            or hops[0]['url'] != url
            or hops[-1] != {'url': receipt.get('url'), 'status': 200}
            or len({hop['url'] for hop in hops}) != len(hops)):
        raise ValueError('Invalid scoped redirect receipt')
    if redirects == 'navigation':
        _navigation_url(url)
    if redirects == 'navigation' and len(hops) > 1 and receipt.get('content_type') != 'text/html':
        raise ValueError('Redirected navigation requires HTML')
    for parent, child in zip(hops, hops[1:]):
        if parent['status'] not in REDIRECT_STATUSES:
            raise ValueError('Invalid redirect status')
        _check_redirect(policy, parent['url'], child['url'], redirects)
