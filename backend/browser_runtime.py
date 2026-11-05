"""Render public publication pages in an isolated CPU-only browser process."""
import ipaddress
import resource
import socket
import time
from pathlib import Path
from urllib.parse import urlsplit

from collectors.banks import public_url


def public_address(url):
    """Accept HTTPS hosts only when every current DNS answer is publicly routed."""
    if not public_url(url):
        return False
    try:
        addresses = socket.getaddrinfo(urlsplit(url).hostname, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    return bool(addresses) and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses)


def _route_public_request(route, requests, root_host, permission=None, denied=None, page_url=None):
    request = route.request
    host = urlsplit(request.url).hostname
    allowed = request.resource_type in ('document', 'script', 'xhr', 'fetch', 'stylesheet')
    if request.resource_type in ('script', 'stylesheet') and host != root_host:
        allowed = False
    reason = None
    if permission is not None and request.resource_type in ('document', 'xhr', 'fetch'):
        from collectors.namespaces import permitted_request
        if not permitted_request(request.url, permission):
            allowed, reason = False, 'permission_denied'
    if len(requests) >= 100:
        allowed, reason = False, 'request_budget_exceeded'
    if not allowed:
        if denied is not None and reason is not None:
            _observe_denied_dependency(request, denied, page_url, reason)
        route.abort()
        return
    if not public_address(request.url):
        route.abort()
        return
    requests.append({'url': request.url, 'type': request.resource_type})
    route.continue_()


def _observe_denied_dependency(request, state, page_url, reason):
    from collectors.browser_client import observable_dependency_url
    if request.resource_type not in ('xhr', 'fetch'):
        return
    if any(item['url'] == request.url for item in state['items']):
        return
    if len(state['items']) >= 16 or state['examined'] >= 32:
        state['truncated'] = True
        return
    state['examined'] += 1
    if request.method != 'GET':
        state['omitted']['non_get'] += 1
        return
    if not observable_dependency_url(request.url) or not observable_dependency_url(page_url):
        state['omitted']['unsafe_url'] += 1
        return
    if not public_address(request.url):
        state['omitted']['non_public_address'] += 1
        return
    # Playwright Request exposes its initiating frame, not its initiating script.
    # Service-worker requests may lack a frame; never invent script attribution.
    try:
        frame_url = request.frame.url
    except Exception:
        frame_url = None
    if not observable_dependency_url(frame_url):
        frame_url = None
    state['items'].append({'url': request.url, 'type': request.resource_type, 'method': 'GET',
        'reason': reason, 'requested_page_url': page_url, 'frame_url': frame_url})


def render_public_page(url, permission=None):
    """Return rendered HTML and observed links without credentials, GPU access or persistent sessions."""
    if not isinstance(url, str) or not public_address(url):
        raise ValueError('A public HTTPS page is required')
    if permission is not None:
        from collectors.namespaces import validate_permission, permitted_request, permission_fingerprint
        validate_permission(permission)
        if not permitted_request(url, permission):
            raise ValueError('Browser URL is outside its evidenced namespace')
    from playwright.sync_api import sync_playwright
    started, requests = time.monotonic(), []
    denied = {'items': [], 'examined': 0, 'truncated': False,
              'omitted': {'unsafe_url': 0, 'non_public_address': 0, 'non_get': 0}}
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])
        try:
            context = browser.new_context(service_workers='block', accept_downloads=False)
            context.route('**/*', lambda route: _route_public_request(route, requests, urlsplit(url).hostname, permission, denied, url))
            page = context.new_page()
            response = page.goto(url, wait_until='networkidle', timeout=45000)
            if response is None or not response.ok or not public_address(page.url):
                raise ValueError('Browser did not receive a public successful response')
            if permission is not None and not permitted_request(page.url, permission):
                raise ValueError('Rendered page is outside its evidenced namespace')
            html = page.content()
            if len(html.encode()) > 5 * 1024 * 1024:
                raise ValueError('Rendered document exceeded the size limit')
            links = page.locator('a[href],iframe[src],embed[src],object[data]').evaluate_all(
                "nodes => nodes.map(n => ({url: n.href || n.src || n.data, label: n.innerText || n.title || ''}))")
            result = {'url': page.url, 'html': html, 'links': links, 'requests': requests,
                      'elapsed_seconds': round(time.monotonic() - started, 2)}
        finally:
            browser.close()
    result['denied_dependencies'] = {key: denied[key] for key in ('items', 'truncated', 'omitted')}
    result['denied_dependencies']['script_attribution'] = 'unavailable'
    result['hosts'] = sorted({urlsplit(item['url']).hostname for item in requests})
    if permission is not None:
        result['permission_fingerprint'] = permission_fingerprint(permission)
    result['peak_child_rss_kib'] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    peak = Path('/sys/fs/cgroup/memory.peak')
    result['container_peak_bytes'] = int(peak.read_text()) if peak.exists() else None
    return result


if __name__ == '__main__':
    import json
    import sys
    print(json.dumps(render_public_page(sys.argv[1], json.loads(sys.argv[2]) if len(sys.argv) == 3 else None), ensure_ascii=False))
