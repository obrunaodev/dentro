import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from browser_runtime import public_address, _route_public_request
from collectors.browser_client import render_application_shell
from collectors.namespaces import permission_fingerprint
from types import SimpleNamespace
from unittest.mock import Mock


class RenderHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(self.server.result).encode())

    def log_message(self, *args):
        pass


class BrowserFallbackTest(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(('127.0.0.1', 0), RenderHandler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.url = 'https://publisher.example.org/concursos/current'
        self.server.requests = []
        self.server.result = {'url': self.url, 'html': '<main><a href="/edital.pdf">Edital</a></main>',
                              'elapsed_seconds': 1.2, 'hosts': ['publisher.example.org']}
        env = patch.dict(os.environ, {'DENTRO_BROWSER_URL': f'http://127.0.0.1:{self.server.server_port}'})
        env.start()
        self.addCleanup(env.stop)

    def test_empty_application_is_rendered_with_observed_provenance(self):
        body = b'<html><head><title>Concursos</title></head><body><div></div><script src="/app.js"></script></body></html>'
        result = render_application_shell(self.url, body, 10000)
        self.assertIn(b'/edital.pdf', result)
        self.assertEqual(result.browser_evidence['url'], self.url)
        self.assertEqual(self.server.requests, [{'url': self.url}])

    def test_readable_html_and_pdf_do_not_use_a_browser(self):
        for body in (b'%PDF-1.7', b'<html><a href="/edital.pdf">Edital</a><script src="/app.js"></script></html>',
                     b'<html><script></script>' + b'Official content ' * 20 + b'</html>'):
            self.assertEqual(render_application_shell(self.url, body, 10000), body)
        self.assertEqual(self.server.requests, [])

    def test_browser_cannot_replace_the_requested_source_or_exceed_its_limit(self):
        self.server.result['url'] = 'https://unrelated.example.org/'
        body = b'<html><script></script></html>'
        with self.assertRaisesRegex(ValueError, 'invalid source'):
            render_application_shell(self.url, body, 10000)
        self.server.result['url'] = self.url
        with self.assertRaisesRegex(ValueError, 'download limit'):
            render_application_shell(self.url, body, 10)

    def test_private_dns_answers_are_rejected(self):
        self.assertFalse(public_address('https://127.0.0.1/'))
        self.assertFalse(public_address('http://publisher.example.org/'))
        with patch('browser_runtime.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('10.0.0.1', 443))]):
            self.assertFalse(public_address(self.url))

    def test_scoped_browser_requires_the_worker_to_acknowledge_its_grants(self):
        permission = {'roots': ['https://publisher.example.org/concursos'], 'exact': []}
        body = b'<html><script></script></html>'
        with self.assertRaisesRegex(ValueError, 'acknowledge'):
            render_application_shell(self.url, body, 10000, permission)
        self.server.result['permission_fingerprint'] = permission_fingerprint(permission)
        self.assertIn(b'/edital.pdf', render_application_shell(self.url, body, 10000, permission))
        self.assertEqual(self.server.requests[-1]['permission'], permission)

    def test_browser_intercepts_sibling_documents_and_xhr_before_network(self):
        permission = {'roots': ['https://publisher.example.org/orgao-a'], 'exact': []}
        for kind in ('document', 'xhr', 'fetch'):
            route = Mock(request=SimpleNamespace(url='https://publisher.example.org/orgao-b', resource_type=kind))
            with patch('browser_runtime.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('8.8.8.8', 443))]):
                _route_public_request(route, [], 'publisher.example.org', permission)
            route.abort.assert_called_once()
            route.continue_.assert_not_called()
