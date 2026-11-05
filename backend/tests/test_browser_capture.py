"""Exact auxiliary captures observe real response boundaries without expanding URL permissions."""
import base64
import copy
import hashlib
import json
import gzip
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urlsplit
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.browser_service import RenderRequest, render
from fastapi import HTTPException
from browser_runtime import _ResponseCapture, _route_public_request
from collectors.browser_client import capture_fingerprint, render_application_shell, validated_capture
from collectors.namespaces import permission_fingerprint
import test_browser_fallback

PAGE = 'https://publisher.example.org/concursos/current'
API = 'https://api.example.org/event/current'
SCRIPT = 'https://publisher.example.org/concursos/app.js'
SCRIPT_BODY = b'window.event="https://api.example.org/event/current";'
EVENT_BODY = b'{"event":"current"}'
SPEC = {'event_url': API, 'script_url': SCRIPT, 'script_sha256': hashlib.sha256(SCRIPT_BODY).hexdigest()}
PERMISSION = {'roots': [], 'exact': [PAGE, API, SCRIPT]}
DNS = [(2, 1, 6, '', ('8.8.8.8', 443))]


def request(url, kind, method='GET', redirected_from=None):
    return SimpleNamespace(url=url, resource_type=kind, method=method, redirected_from=redirected_from)


def response(url, kind, raw, method='GET', status=200, redirected_from=None):
    headers = {'content-type': 'application/json' if kind in ('xhr', 'fetch') else 'application/javascript',
               'content-length': str(len(raw))}
    return SimpleNamespace(url=url, request=request(url, kind, method, redirected_from), status=status,
                           header_value=lambda name: headers.get(name), body=Mock(return_value=raw))


def report():
    observer = _ResponseCapture(PAGE, PERMISSION, SPEC)
    for captured in (response(API, 'xhr', EVENT_BODY), response(SCRIPT, 'script', SCRIPT_BODY)):
        observer.allow_request(captured.request)
        observer.observe(captured)
    return observer.finish()


class _LiteralAnchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'a' and 'href' in values:
            self.urls.append(values['href'])


class ActualBrowserCaptureTest(unittest.TestCase):
    def test_original_cgu_capture_matches_eight_literal_anchors_without_constructing_urls(self):
        path = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-cgu-browser-capture.json'
        artifact = json.loads(path.read_text())
        captured = validated_capture({'capture': artifact['capture']}, artifact['request']['url'],
                                     artifact['request']['permission'], artifact['request']['capture'])
        event = json.loads(base64.b64decode(captured['event']['body_base64']))
        raw = gzip.decompress(base64.b64decode(artifact['dom']['body']))
        self.assertEqual(hashlib.sha256(raw).hexdigest(), artifact['dom']['sha256'])
        parser = _LiteralAnchors()
        parser.feed(raw.decode('utf-8'))
        observed = []
        for variant in event['arquivosEdital']:
            matches = [url for url in parser.urls if urlsplit(url).path.rsplit('/', 1)[-1] == variant['nomeArquivo']]
            self.assertEqual(len(matches), 1)
            observed.extend(matches)
        self.assertEqual(len(observed), 8)
        self.assertEqual(observed, [row['observed_anchor_url'] for row in artifact['independently_matched_publication_variants']])
        self.assertIn('?_=', captured['event']['request_url'])
        self.assertFalse(event['isInscricaoAberta'])
        self.assertEqual(event['eventoStatus'], 'Abertura')
        self.assertFalse(artifact['limitations']['source_head_integration'])
        self.assertFalse(artifact['limitations']['native_legal_identity_verified'])
        self.assertEqual(artifact['limitations']['files_downloaded'], 0)


class CaptureRuntimeTest(unittest.TestCase):
    def test_actual_response_bytes_and_script_hash_remain_separate_from_dom(self):
        captured = report()
        self.assertEqual(base64.b64decode(captured['event']['body_base64']), EVENT_BODY)
        self.assertEqual(captured['event']['request_url'], API)
        self.assertEqual(captured['event']['final_url'], API)
        self.assertEqual(captured['event']['status'], 200)
        self.assertGreater(captured['event']['checked_at'], 0)
        self.assertNotIn('body_base64', captured['script'])
        self.assertEqual(captured['script']['sha256'], SPEC['script_sha256'])

    def test_post_redirect_duplicate_missing_and_wrong_script_are_unqualified(self):
        for forbidden in (request(API, 'xhr', 'POST'), request(API, 'xhr', redirected_from=request(API, 'xhr'))):
            observer = _ResponseCapture(PAGE, PERMISSION, SPEC)
            route = Mock(request=forbidden)
            with patch('browser_runtime.socket.getaddrinfo', return_value=DNS):
                _route_public_request(route, [], 'publisher.example.org', PERMISSION, capture=observer)
            route.abort.assert_called_once()
            route.continue_.assert_not_called()
            with self.assertRaises(ValueError):
                observer.finish()
        observer = _ResponseCapture(PAGE, PERMISSION, SPEC)
        self.assertTrue(observer.allow_request(request(API, 'xhr')))
        self.assertFalse(observer.allow_request(request(API, 'xhr')))
        with self.assertRaises(ValueError):
            observer.finish()
        observer = _ResponseCapture(PAGE, PERMISSION, SPEC)
        observer.observe(response(API, 'xhr', EVENT_BODY))
        observer.observe(response(SCRIPT, 'script', b'wrong-script'))
        with self.assertRaisesRegex(ValueError, 'digest'):
            observer.finish()

    def test_captured_redirect_cannot_follow_even_an_otherwise_allowed_page(self):
        observer = _ResponseCapture(PAGE, PERMISSION, SPEC)
        route = Mock(request=request(PAGE, 'document', redirected_from=request(API, 'xhr')))
        with patch('browser_runtime.socket.getaddrinfo') as dns:
            _route_public_request(route, [], 'publisher.example.org', PERMISSION, capture=observer)
        route.abort.assert_called_once()
        route.continue_.assert_not_called()
        dns.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'redirected outside'):
            observer.finish()

    def test_declared_and_retained_limits_reject_large_response_without_proof(self):
        for declared in (True, False):
            observer = _ResponseCapture(PAGE, PERMISSION, SPEC)
            large = response(API, 'xhr', b'x' * (1024 * 1024 + 1))
            if not declared:
                large.header_value = lambda name: 'application/json' if name == 'content-type' else None
            observer.observe(large)
            observer.observe(response(SCRIPT, 'script', SCRIPT_BODY))
            with self.assertRaisesRegex(ValueError, 'byte budget'):
                observer.finish()
            self.assertEqual(large.body.call_count, 0 if declared else 1)

    def test_capture_never_approves_sibling_api_query_or_cdn(self):
        observer = _ResponseCapture(PAGE, PERMISSION, SPEC)
        for url in (API + '/sibling', API + '?_=123', 'https://cdn.example.org/file.pdf'):
            route = Mock(request=request(url, 'xhr'))
            with patch('browser_runtime.socket.getaddrinfo', return_value=DNS):
                _route_public_request(route, [], 'publisher.example.org', PERMISSION, capture=observer)
            route.abort.assert_called_once()
            route.continue_.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'exact'):
            capture_fingerprint(PAGE, {'roots': [API], 'exact': [PAGE, SCRIPT]}, SPEC)
        foreign = {**SPEC, 'script_url': 'https://other.example.org/app.js'}
        with self.assertRaisesRegex(ValueError, 'origin'):
            capture_fingerprint(PAGE, {'roots': [], 'exact': [PAGE, API, foreign['script_url']]}, foreign)


class CachebusterCaptureTest(unittest.TestCase):
    def spec(self):
        witness = {'url': API + '?_=123', 'type': 'xhr', 'method': 'GET', 'reason': 'permission_denied',
                   'requested_page_url': PAGE, 'frame_url': PAGE}
        return {**SPEC, 'cache_buster': {'parameter': '_', 'type': 'ascii_decimal', 'observed_dependency': witness}}

    def test_evidenced_decimal_alias_is_one_get_and_preserves_actual_url(self):
        spec = self.spec()
        observer = _ResponseCapture(PAGE, PERMISSION, spec)
        event = response(API + '?_=987654321', 'xhr', EVENT_BODY)
        route = Mock(request=event.request)
        with patch('browser_runtime.socket.getaddrinfo', return_value=DNS):
            _route_public_request(route, [], 'publisher.example.org', PERMISSION, capture=observer)
        route.continue_.assert_called_once()
        route.abort.assert_not_called()
        observer.observe(event)
        observer.observe(response(SCRIPT, 'script', SCRIPT_BODY))
        result = observer.finish()
        self.assertEqual(result['event']['request_url'], API + '?_=987654321')
        self.assertEqual(result['event']['final_url'], API + '?_=987654321')
        self.assertEqual(result['fingerprint'], capture_fingerprint(PAGE, PERMISSION, spec))
        self.assertNotEqual(result['fingerprint'], capture_fingerprint(PAGE, PERMISSION, SPEC))
        self.assertEqual(PERMISSION['exact'], [PAGE, API, SCRIPT])

    def test_unknown_duplicate_query_keys_credentials_case_and_siblings_never_continue(self):
        aliases = [API + query for query in ('?x=1', '?_=1&_=2', '?_=1&token=x', '?_=١', '?_=123456789012345678901',
                                            '?_=%31', '?%5f=1', '?_=-1', '?_=1#fragment', '/?_=1', '/child?_=1')]
        aliases += [API.replace('current', 'Current') + '?_=1', API.replace('api.example', 'API.example') + '?_=1',
                    API.replace('https://', 'https://user:secret@') + '?_=1']
        for url in aliases:
            observer = _ResponseCapture(PAGE, PERMISSION, self.spec())
            route = Mock(request=request(url, 'xhr'))
            with self.subTest(url=url), patch('browser_runtime.socket.getaddrinfo', return_value=DNS):
                _route_public_request(route, [], 'publisher.example.org', PERMISSION, capture=observer)
            route.abort.assert_called_once()
            route.continue_.assert_not_called()
            with self.assertRaises(ValueError):
                observer.finish()

    def test_alias_post_redirect_ancestry_and_second_alias_are_rejected(self):
        for forbidden in (request(API + '?_=1', 'xhr', 'POST'),
                          request(PAGE, 'document', redirected_from=request(API + '?_=1', 'xhr'))):
            observer = _ResponseCapture(PAGE, PERMISSION, self.spec())
            route = Mock(request=forbidden)
            with patch('browser_runtime.socket.getaddrinfo') as dns:
                _route_public_request(route, [], 'publisher.example.org', PERMISSION, capture=observer)
            route.abort.assert_called_once()
            route.continue_.assert_not_called()
            dns.assert_not_called()
            with self.assertRaises(ValueError):
                observer.finish()
        observer = _ResponseCapture(PAGE, PERMISSION, self.spec())
        self.assertTrue(observer.allow_request(request(API + '?_=1', 'xhr')))
        self.assertFalse(observer.allow_request(request(API + '?_=2', 'xhr')))
        with self.assertRaises(ValueError):
            observer.finish()

    def test_policy_requires_exact_event_grant_and_actual_denied_canonical_frame(self):
        for field, value in (('frame_url', None), ('reason', 'request_budget_exceeded'), ('url', API), ('method', 'POST')):
            spec = self.spec()
            spec['cache_buster']['observed_dependency'][field] = value
            with self.assertRaises(ValueError):
                capture_fingerprint(PAGE, PERMISSION, spec)
        with self.assertRaises(ValueError):
            capture_fingerprint(PAGE, {'roots': [API], 'exact': [PAGE, SCRIPT]}, self.spec())
        with self.assertRaisesRegex(ValueError, 'acknowledge'):
            validated_capture({'capture': report()}, PAGE, PERMISSION, self.spec())


class CaptureClientTest(unittest.TestCase):
    setUp = test_browser_fallback.BrowserFallbackTest.setUp

    def test_service_and_client_require_exact_capture_acknowledgement(self):
        self.url = PAGE
        captured = report()
        worker = {'url': PAGE, 'html': '<html>canonical DOM<script></script></html>',
                  'capture': captured, 'permission_fingerprint': permission_fingerprint(PERMISSION)}
        process = Mock(returncode=0)
        process.communicate.return_value = (json.dumps(worker).encode(), b'')
        with patch('app.browser_service.subprocess.Popen', return_value=process) as launch:
            result = render(RenderRequest(url=PAGE, permission=PERMISSION, capture=SPEC))
        self.assertEqual(json.loads(launch.call_args.args[0][-1]), SPEC)
        self.server.result = result
        body = render_application_shell(PAGE, b'<html><script></script></html>', 10000, PERMISSION, SPEC)
        self.assertEqual(body.browser_evidence['capture'], captured)
        self.assertEqual(bytes(body), worker['html'].encode())
        self.assertEqual(self.server.requests[-1]['capture'], SPEC)
        self.server.result.pop('capture')
        with self.assertRaisesRegex(ValueError, 'acknowledge'):
            render_application_shell(PAGE, b'<html><script></script></html>', 10000, PERMISSION, SPEC)

    def test_service_rejects_old_worker_capture_before_returning_html(self):
        process = Mock(returncode=0)
        process.communicate.return_value = (json.dumps({'url': PAGE, 'html': '<html></html>'}).encode(), b'')
        with patch('app.browser_service.subprocess.Popen', return_value=process):
            with self.assertRaises(HTTPException) as raised:
                render(RenderRequest(url=PAGE, permission=PERMISSION, capture=SPEC))
        self.assertEqual(raised.exception.status_code, 502)
        self.assertIn('acknowledge', raised.exception.detail)

    def test_invalid_capture_receipts_fail_closed(self):
        original = report()
        variants = []
        for name, field, value in [('event', 'method', 'POST'), ('event', 'final_url', API + '/other'),
                                   ('event', 'body_base64', 'bad!'), ('event', 'checked_at', float('nan')),
                                   ('script', 'sha256', 'a' * 64)]:
            altered = copy.deepcopy(original)
            altered[name][field] = value
            variants.append(altered)
        variants.append({**original, 'fingerprint': 'old-worker'})
        for altered in variants:
            with self.assertRaises(ValueError):
                validated_capture({'capture': altered}, PAGE, PERMISSION, SPEC)


if __name__ == '__main__':
    unittest.main()
