"""Request rendering only when ordinary HTML exposes a JavaScript-only application shell."""
import json
import hashlib
import os
from urllib.request import Request, urlopen

from .banks import public_url
from .document_html import DocumentHTML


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
    if permission is not None and result.get('permission_fingerprint') != fingerprint:
        raise ValueError('Browser did not acknowledge scoped URL permissions')
    if (not isinstance(result, dict) or not isinstance(result.get('html'), str)
            or result.get('url') != url or not public_url(result['url'])):
        raise ValueError('Browser returned an invalid source document')
    rendered = result['html'].encode()
    if len(rendered) > limit:
        raise ValueError('Rendered source exceeded the download limit')
    return RenderedBody(rendered, {'url': result['url'], 'elapsed_seconds': result.get('elapsed_seconds'),
                                   'representation': 'rendered_utf8', 'sha256': hashlib.sha256(rendered).hexdigest(),
                                   'hosts': result.get('hosts')})
