"""Denied browser data requests remain bounded observations, never URL grants."""
import copy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.browser_service import RenderRequest, render
from browser_runtime import _route_public_request
from collectors.browser_client import render_application_shell
from collectors.namespaces import permission_fingerprint
import test_browser_fallback

PAGE = 'https://publisher.example.org/concursos/current'
API = 'https://api.example.org/event/current'
DNS = [(2, 1, 6, '', ('8.8.8.8', 443))]


def item(url=API):
    return {'url': url, 'type': 'xhr', 'method': 'GET', 'reason': 'permission_denied',
            'requested_page_url': PAGE, 'frame_url': PAGE}


class DeniedDependencyRuntimeTest(unittest.TestCase):
    def route(self, url=API, kind='xhr', method='GET', frame=None):
        return Mock(request=SimpleNamespace(url=url, resource_type=kind, method=method,
                    frame=frame if frame is not None else SimpleNamespace(url=PAGE)))

    def observe(self, route, state, requests=None):
        with patch('browser_runtime.socket.getaddrinfo', return_value=DNS):
            _route_public_request(route, [] if requests is None else requests, 'publisher.example.org',
                                  {'roots': [], 'exact': [PAGE]}, state, PAGE)
        route.abort.assert_called_once()
        route.continue_.assert_not_called()

    def test_denied_public_get_records_real_frame_and_never_allows_network(self):
        state = {'items': [], 'examined': 0, 'truncated': False,
                 'omitted': {'unsafe_url': 0, 'non_public_address': 0, 'non_get': 0}}
        self.observe(self.route(), state)
        self.observe(self.route(), state)
        self.assertEqual(state['items'], [item()])
        self.assertEqual(state['examined'], 1)

    def test_post_credential_private_and_unknown_query_requests_are_not_recorded(self):
        state = {'items': [], 'examined': 0, 'truncated': False,
                 'omitted': {'unsafe_url': 0, 'non_public_address': 0, 'non_get': 0}}
        for route in (self.route(method='POST'), self.route(kind='document'),
                      self.route('https://user:secret@api.example.org/event'),
                      self.route(API + '?token=private'), self.route(API + '#private')):
            self.observe(route, state)
        with patch('browser_runtime.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('10.0.0.1', 443))]):
            _route_public_request(self.route(), [], 'publisher.example.org',
                                  {'roots': [], 'exact': [PAGE]}, state, PAGE)
        self.assertEqual(state['items'], [])
        self.assertEqual(state['omitted'], {'unsafe_url': 3, 'non_public_address': 1, 'non_get': 1})

    def test_observations_cap_at_sixteen_and_dns_attempts_at_thirty_two(self):
        state = {'items': [], 'examined': 0, 'truncated': False,
                 'omitted': {'unsafe_url': 0, 'non_public_address': 0, 'non_get': 0}}
        for number in range(20):
            self.observe(self.route(API + str(number)), state)
        self.assertEqual(len(state['items']), 16)
        self.assertTrue(state['truncated'])
        state = {'items': [], 'examined': 0, 'truncated': False,
                 'omitted': {'unsafe_url': 0, 'non_public_address': 0, 'non_get': 0}}
        with patch('browser_runtime.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('10.0.0.1', 443))]) as dns:
            for _ in range(40):
                _route_public_request(self.route(), [], 'publisher.example.org',
                                      {'roots': [], 'exact': [PAGE]}, state, PAGE)
        self.assertEqual(dns.call_count, 32)
        self.assertTrue(state['truncated'])

    def test_missing_frame_is_explicit_and_numeric_cachebuster_remains_exact(self):
        class MissingFrame:
            url, resource_type, method = API + '?_=123', 'fetch', 'GET'
            @property
            def frame(self):
                raise RuntimeError('Frame unavailable at browser boundary')
        state = {'items': [], 'examined': 0, 'truncated': False,
                 'omitted': {'unsafe_url': 0, 'non_public_address': 0, 'non_get': 0}}
        self.observe(Mock(request=MissingFrame()), state)
        self.assertIsNone(state['items'][0]['frame_url'])
        self.assertEqual(state['items'][0]['url'], API + '?_=123')


class DeniedDependencyClientTest(unittest.TestCase):
    setUp = test_browser_fallback.BrowserFallbackTest.setUp

    def test_validated_observations_survive_service_and_client_without_qualifying_source(self):
        report = {'items': [item()], 'truncated': False, 'script_attribution': 'unavailable'}
        worker = {'url': PAGE, 'html': '<html><script></script></html>', 'hosts': ['publisher.example.org'],
                  'denied_dependencies': report}
        process = Mock(returncode=0)
        process.communicate.return_value = (json.dumps(worker).encode(), b'')
        with patch('app.browser_service.subprocess.Popen', return_value=process):
            exposed = render(RenderRequest(url=PAGE))
        self.assertEqual(exposed['denied_dependencies'], report)
        self.url = PAGE
        self.server.result = exposed
        permission = {'roots': [], 'exact': [PAGE]}
        self.server.result['permission_fingerprint'] = permission_fingerprint(permission)
        body = render_application_shell(PAGE, b'<html><script></script></html>', 10000, permission)
        self.assertEqual(body.browser_evidence['denied_dependencies'], report)
        self.assertEqual(bytes(body), worker['html'].encode())
        self.assertEqual(self.server.requests[-1]['permission'], permission)

    def test_malformed_or_secret_observations_are_rejected_at_client_boundary(self):
        report = {'items': [item()], 'truncated': False, 'script_attribution': 'unavailable'}
        variants = []
        for key, value in (('url', API + '?token=secret'), ('method', 'POST'), ('frame_url', 'https://user:secret@publisher.example.org/')):
            bad = copy.deepcopy(report)
            bad['items'][0][key] = value
            variants.append(bad)
        variants.extend([{'items': [item()] * 17, 'truncated': True, 'script_attribution': 'unavailable'},
                         {'items': [item()], 'truncated': False, 'script_attribution': 'invented.js'},
                         {'items': [], 'truncated': False, 'script_attribution': 'unavailable',
                          'omitted': {'unsafe_url': 33, 'non_public_address': 0, 'non_get': 0}}])
        for bad in variants:
            self.server.result.update(url=PAGE, denied_dependencies=bad)
            with self.assertRaisesRegex(ValueError, 'dependency'):
                render_application_shell(PAGE, b'<html><script></script></html>', 10000)
