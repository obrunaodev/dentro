"""Request rendering only when ordinary HTML exposes a JavaScript-only application shell."""
import json
import base64
import math
import re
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


def capture_fingerprint(page, permission, capture):
    """Bind one exact event/script observation to already supplied URL permissions."""
    from .namespaces import permission_fingerprint
    if (not observable_dependency_url(page) or not isinstance(capture, dict) or not {'event_url', 'script_url', 'script_sha256'} <= set(capture) <= {'event_url', 'script_url', 'script_sha256', 'cache_buster'}
            or any(not observable_dependency_url(capture[name]) for name in ('event_url', 'script_url'))
            or not isinstance(capture['script_sha256'], str) or re.fullmatch('[a-f0-9]{64}', capture['script_sha256']) is None):
        raise ValueError('Invalid exact browser capture request')
    if 'cache_buster' in capture:
        _validate_cache_buster(page, capture)
    granted = permission_fingerprint(permission)
    if any(capture[name] not in permission['exact'] for name in ('event_url', 'script_url')):
        raise ValueError('Browser capture requires explicitly exact event and script grants')
    source, script = urlsplit(page), urlsplit(capture['script_url'])
    if (source.scheme, source.netloc) != (script.scheme, script.netloc) or capture['event_url'] == capture['script_url']:
        raise ValueError('Captured script must belong to the canonical page origin')
    return hashlib.sha256(json.dumps({'protocol': 1, 'page': page, 'permission': granted, 'capture': capture},
                                    sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def event_capture_url(url, capture):
    """Match only the exact endpoint or its explicitly evidenced decimal cachebuster subtype."""
    if not isinstance(url, str) or not isinstance(capture, dict) or not isinstance(capture.get('event_url'), str):
        return False
    if url == capture['event_url']:
        return True
    if 'cache_buster' not in capture:
        return False
    base, separator, query = url.partition('?')
    return base == capture['event_url'] and bool(separator) and re.fullmatch(r'_=[0-9]{1,20}', query) is not None


def _validate_cache_buster(page, capture):
    policy = capture['cache_buster']
    if (not isinstance(policy, dict) or set(policy) != {'parameter', 'type', 'observed_dependency'}
            or policy['parameter'] != '_' or policy['type'] != 'ascii_decimal' or urlsplit(capture['event_url']).query):
        raise ValueError('Invalid evidenced decimal cachebuster policy')
    witness = policy['observed_dependency']
    _denied_dependencies({'denied_dependencies': {'items': [witness], 'truncated': False,
        'script_attribution': 'unavailable'}}, page)
    if (witness['reason'] != 'permission_denied' or witness['frame_url'] != page
            or witness['url'] == capture['event_url'] or not event_capture_url(witness['url'], capture)):
        raise ValueError('Cachebuster requires a denied exact event request in the canonical frame')


def validated_capture(result, page, permission, capture):
    """Reject missing, old-worker or mismatched event/script acknowledgements before returning DOM."""
    expected = capture_fingerprint(page, permission, capture)
    report = result.get('capture')
    if not isinstance(report, dict) or set(report) != {'fingerprint', 'event', 'script'} or report['fingerprint'] != expected:
        raise ValueError('Browser did not acknowledge exact response capture')
    common = {'request_url', 'final_url', 'status', 'method', 'resource_type', 'sha256', 'bytes', 'content_type', 'checked_at'}
    for name, limit in (('event', 1024 * 1024), ('script', 2 * 1024 * 1024)):
        row = report[name]
        keys = common | ({'body_base64'} if name == 'event' else set())
        if (not isinstance(row, dict) or set(row) != keys or not (event_capture_url(row['request_url'], capture) if name == 'event' else row['request_url'] == capture['script_url'])
                or row['final_url'] != row['request_url'] or row['status'] != 200 or row['method'] != 'GET'
                or row['resource_type'] not in (('xhr', 'fetch') if name == 'event' else ('script',))
                or type(row['bytes']) is not int or not 0 < row['bytes'] <= limit
                or not isinstance(row['sha256'], str) or re.fullmatch('[a-f0-9]{64}', row['sha256']) is None
                or type(row['checked_at']) not in (int, float) or not math.isfinite(row['checked_at']) or row['checked_at'] <= 0
                or not isinstance(row['content_type'], str) or len(row['content_type']) > 512):
            raise ValueError('Browser returned an invalid exact response capture')
        if name == 'script' and row['sha256'] != capture['script_sha256']:
            raise ValueError('Observed application script differs from its reviewed digest')
        if name == 'event':
            if (not isinstance(row['body_base64'], str) or len(row['body_base64']) > 4 * ((limit + 2) // 3)
                    or row['content_type'].split(';')[0].strip().lower() != 'application/json'):
                raise ValueError('Invalid bounded JSON response capture')
            body = base64.b64decode(row['body_base64'], validate=True)
            if len(body) != row['bytes'] or hashlib.sha256(body).hexdigest() != row['sha256']:
                raise ValueError('Captured JSON bytes differ from the response acknowledgement')
    return report


class RenderedBody(bytes):
    """Carry browser provenance alongside the rendered bytes archived by the collector."""
    def __new__(cls, body, evidence):
        instance = super().__new__(cls, body)
        instance.browser_evidence = evidence
        return instance


def render_application_shell(url, body, limit, permission=None, capture=None):
    """Keep ordinary HTTP as the fast path and preserve explicit rendering provenance."""
    if not isinstance(url, str) or not isinstance(body, bytes) or type(limit) is not int:
        raise ValueError('Invalid browser fallback request')
    base = os.environ.get('DENTRO_BROWSER_URL')
    if capture is not None:
        capture_fingerprint(url, permission, capture)
        if not base or b'<script' not in body.lower() or b'<html' not in body.lower():
            raise ValueError('Exact capture requires an available browser and original application HTML')
    if not base or b'<script' not in body.lower() or b'<html' not in body.lower():
        return body
    html = body.decode('utf-8', errors='replace')
    parser = DocumentHTML()
    parser.feed(html)
    text = ' '.join(parser.parts).strip()
    if capture is None and (len(text) >= 100 or parser.labeled_links):
        return body
    payload = {'url': url}
    if capture is not None:
        payload['capture'] = capture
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
    if capture is not None:
        evidence['capture'] = validated_capture(result, url, permission, capture)
    denied = _denied_dependencies(result, url)
    if denied is not None:
        evidence['denied_dependencies'] = denied
    return RenderedBody(rendered, evidence)
