"""Request rendering only when ordinary HTML exposes a JavaScript-only application shell."""
import json
import hashlib
import os
from urllib.parse import parse_qsl, urlsplit
from urllib.request import Request, urlopen

from .banks import public_url
from .document_html import DocumentHTML


def observable_dependency_url(url):
    """Accept only credential-free public URLs with no query or a numeric cachebuster."""
    if not public_url(url) or len(url) > 8192:
        return False
    parsed = urlsplit(url)
    if parsed.fragment:
        return False
    query = parse_qsl(parsed.query, keep_blank_values=True)
    return not query or len(query) == 1 and query[0][0] == '_' and query[0][1].isascii() and query[0][1].isdigit()


def _denied_dependencies(result, page):
    report = result.get('denied_dependencies')
    if report is None:
        return None
    if (not isinstance(report, dict) or not {'items', 'truncated', 'script_attribution'} <= set(report) <= {'items', 'truncated', 'script_attribution', 'omitted'}
            or not isinstance(report['items'], list) or len(report['items']) > 16
            or type(report['truncated']) is not bool or report['script_attribution'] != 'unavailable'):
        raise ValueError('Browser returned invalid denied dependency observations')
    if 'omitted' in report:
        omitted = report['omitted']
        if (not isinstance(omitted, dict) or set(omitted) != {'unsafe_url', 'non_public_address', 'non_get'}
                or any(type(value) is not int or not 0 <= value <= 32 for value in omitted.values())
                or sum(omitted.values()) + len(report['items']) > 32):
            raise ValueError('Browser returned invalid omitted dependency counts')
    seen = set()
    for item in report['items']:
        if (not isinstance(item, dict) or set(item) != {'url', 'type', 'method', 'reason', 'requested_page_url', 'frame_url'}
                or not observable_dependency_url(item['url']) or item['url'] in seen
                or item['type'] not in ('xhr', 'fetch') or item['method'] != 'GET'
                or item['reason'] not in ('permission_denied', 'request_budget_exceeded')
                or item['requested_page_url'] != page or not observable_dependency_url(item['requested_page_url'])
                or item['frame_url'] is not None and not observable_dependency_url(item['frame_url'])):
            raise ValueError('Browser returned invalid denied dependency observation')
        seen.add(item['url'])
    return report


class RenderedBody(bytes):
    """Carry browser provenance alongside the rendered bytes archived by the collector."""
    def __new__(cls, body, evidence):
        instance = super().__new__(cls, body)
        instance.browser_evidence = evidence
        return instance


def render_application_shell(url, body, limit, permission=None):
    """Keep ordinary HTTP as the fast path and preserve explicit rendering provenance."""
    if not isinstance(url, str) or not isinstance(body, bytes) or type(limit) is not int:
        raise ValueError('Invalid browser fallback request')
    base = os.environ.get('DENTRO_BROWSER_URL')
    if not base or b'<script' not in body.lower() or b'<html' not in body.lower():
        return body
    html = body.decode('utf-8', errors='replace')
    parser = DocumentHTML()
    parser.feed(html)
    text = ' '.join(parser.parts).strip()
    if len(text) >= 100 or parser.labeled_links:
        return body
    payload = {'url': url}
    if permission is not None:
        from .namespaces import permission_fingerprint, permitted_request
        fingerprint = permission_fingerprint(permission)
        if not permitted_request(url, permission):
            raise ValueError('Browser URL is outside its evidenced namespace')
        payload['permission'] = permission
    request = Request(base.rstrip('/') + '/render', data=json.dumps(payload).encode(),
                      headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=60) as response:
        raw = response.read(6 * 1024 * 1024 + 1)
    if len(raw) > 6 * 1024 * 1024:
        raise ValueError('Browser response exceeded the size limit')
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError('Browser returned an invalid source document')
    if permission is not None and result.get('permission_fingerprint') != fingerprint:
        raise ValueError('Browser did not acknowledge scoped URL permissions')
    if (not isinstance(result, dict) or not isinstance(result.get('html'), str)
            or result.get('url') != url or not public_url(result['url'])):
        raise ValueError('Browser returned an invalid source document')
    rendered = result['html'].encode()
    if len(rendered) > limit:
        raise ValueError('Rendered source exceeded the download limit')
    evidence = {'url': result['url'], 'elapsed_seconds': result.get('elapsed_seconds'),
                                   'representation': 'rendered_utf8', 'sha256': hashlib.sha256(rendered).hexdigest(),
                                   'hosts': result.get('hosts')}
    denied = _denied_dependencies(result, url)
    if denied is not None:
        evidence['denied_dependencies'] = denied
    return RenderedBody(rendered, evidence)
