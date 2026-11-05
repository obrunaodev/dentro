"""Render public publication pages in an isolated CPU-only browser process."""
import ipaddress
import base64
import hashlib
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


def _route_public_request(route, requests, root_host, permission=None, denied=None, page_url=None, capture=None):
    request = route.request
    host = urlsplit(request.url).hostname
    if capture is not None and not capture.allow_request(request):
        route.abort()
        return
    allowed = request.resource_type in ('document', 'script', 'xhr', 'fetch', 'stylesheet')
    if request.resource_type in ('script', 'stylesheet') and host != root_host:
        allowed = False
    reason = None
    if permission is not None and request.resource_type in ('document', 'xhr', 'fetch'):
        from collectors.namespaces import permitted_request
        if not permitted_request(request.url, permission) and not (capture is not None and capture.permits_event(request)):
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


class _ResponseCapture:
    def __init__(self, page, permission, spec):
        from collectors.browser_client import capture_fingerprint
        self.fingerprint = capture_fingerprint(page, permission, spec)
        self.spec, self.seen, self.responses, self.failure = spec, {}, {}, None
        self.page, self.permission = page, permission

    def allow_request(self, request):
        targets = {'event': self.spec['event_url'], 'script': self.spec['script_url']}
        previous = request.redirected_from
        for _ in range(16):
            if previous is None:
                break
            if previous.url == self.spec['script_url'] or self.permits_event_url(previous.url):
                self.failure = 'Captured request redirected outside its exact response URL'
                return False
            previous = previous.redirected_from
        if previous is not None:
            self.failure = 'Browser redirect chain exceeds the capture boundary'
            return False
        for kind, target in targets.items():
            if not (self.permits_event_url(request.url) if kind == 'event' else request.url == target):
                continue
            self.seen[kind] = self.seen.get(kind, 0) + 1
            if (request.method != 'GET' or request.redirected_from is not None or self.seen[kind] != 1
                    or request.resource_type not in (('xhr', 'fetch') if kind == 'event' else ('script',))):
                self.failure = 'Duplicate, redirected or non-GET browser capture request'
                return False
        return True

    def permits_event_url(self, url):
        from collectors.browser_client import event_capture_url
        return event_capture_url(url, self.spec)

    def permits_event(self, request):
        return self.permits_event_url(request.url) and request.method == 'GET' and request.resource_type in ('xhr', 'fetch')

    def observe(self, response):
        for kind in ('event', 'script'):
            matches = self.permits_event_url(response.url) if kind == 'event' else response.url == self.spec['script_url']
            if matches:
                if kind in self.responses:
                    self.failure = 'Duplicate browser capture response'
                else:
                    self.responses[kind] = response

    def finish(self):
        from collectors.browser_client import validated_capture
        if self.failure is not None or set(self.responses) != {'event', 'script'}:
            raise ValueError(self.failure or 'Required event or application-script response is missing')
        report = {'fingerprint': self.fingerprint}
        for kind, limit in (('event', 1024 * 1024), ('script', 2 * 1024 * 1024)):
            response = self.responses[kind]
            request = response.request
            if response.status != 200 or request.method != 'GET' or request.redirected_from is not None:
                raise ValueError('Captured response is unsuccessful, redirected or non-GET')
            length = response.header_value('content-length')
            if length is not None and (not length.isdigit() or int(length) > limit):
                raise ValueError('Captured response exceeds its declared byte budget')
            # Playwright buffers body() internally. These caps bound retained proof;
            # the existing container memory/time limits bound browser buffering.
            body = response.body()
            if len(body) > limit:
                raise ValueError('Captured response exceeds its retained byte budget')
            report[kind] = {'request_url': request.url, 'final_url': response.url, 'status': response.status,
                'method': request.method, 'resource_type': request.resource_type, 'sha256': hashlib.sha256(body).hexdigest(),
                'bytes': len(body), 'content_type': response.header_value('content-type'), 'checked_at': time.time()}
            if kind == 'event':
                report[kind]['body_base64'] = base64.b64encode(body).decode('ascii')
        return validated_capture({'capture': report}, self.page, self.permission, self.spec)


def render_public_page(url, permission=None, capture=None):
    """Return rendered HTML and observed links without credentials, GPU access or persistent sessions."""
    if not isinstance(url, str) or not public_address(url):
        raise ValueError('A public HTTPS page is required')
    if permission is not None:
        from collectors.namespaces import validate_permission, permitted_request, permission_fingerprint
        validate_permission(permission)
        if not permitted_request(url, permission):
            raise ValueError('Browser URL is outside its evidenced namespace')
    observer = _ResponseCapture(url, permission, capture) if capture is not None else None
    from playwright.sync_api import sync_playwright
    started, requests = time.monotonic(), []
    denied = {'items': [], 'examined': 0, 'truncated': False,
              'omitted': {'unsafe_url': 0, 'non_public_address': 0, 'non_get': 0}}
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True, args=['--disable-dev-shm-usage'])
        try:
            context = browser.new_context(service_workers='block', accept_downloads=False)
            context.route('**/*', lambda route: _route_public_request(route, requests, urlsplit(url).hostname, permission, denied, url, observer))
            page = context.new_page()
            if observer is not None:
                page.on('response', observer.observe)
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
            if observer is not None:
                result['capture'] = observer.finish()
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
    if observer is not None:
        import json
        if len(json.dumps(result).encode()) > 6 * 1024 * 1024:
            raise ValueError('Captured browser result exceeded the aggregate response limit')
    return result


if __name__ == '__main__':
    import json
    import sys
    print(json.dumps(render_public_page(sys.argv[1], json.loads(sys.argv[2]) if len(sys.argv) > 2 else None,
        json.loads(sys.argv[3]) if len(sys.argv) > 3 else None), ensure_ascii=False))
