"""Check the isolated qualification gateway through actual local HTTP and native renders."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import http.client
from http.server import ThreadingHTTPServer
import socket
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from rebuild.native.adapter import NativeExtractionError
from rebuild.native.pixel_vision import _canonical, _digest, _json
from rebuild.native.test_pixel_vision import CONTEXT, PINS, SCAN, TARGET, Handler
from rebuild.repair.isolated_vision_gateway import qualification_claim, qualification_gateway
from rebuild.repair.vision_gateway import AdmissionPermit, GuardedPixelVisionProvider


class _Ollama(Handler):
    def do_POST(self):
        self.server.calls.append(self.path)
        self.server.requests.append(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.entered.set()
        self.server.release.wait(4)
        if self.server.mode == 'disconnect':
            return
        value = {'model': PINS['model']['name'], 'done': True, 'done_reason': 'stop', 'eval_count': 8,
                 'message': {'role': 'assistant', 'content': '{"transcript":"18ª Turma"}'}}
        raw = _canonical(value)
        if self.server.mode == 'truncated':
            return self.respond(raw[:30], declared=len(raw))
        self.server.responses.append(raw)
        self.respond(raw)


@contextmanager
def _upstream(*, mode='valid', blocked=False):
    with ThreadingHTTPServer(('127.0.0.1', 0), _Ollama) as server:
        server.mode, server.calls, server.requests, server.responses = mode, [], [], []
        server.entered, server.release = threading.Event(), threading.Event()
        if not blocked:
            server.release.set()
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', server
        finally:
            server.release.set()
            server.shutdown()
            thread.join()


def _connect(server):
    url = urlsplit(server.url)
    return http.client.HTTPConnection(url.hostname, url.port, timeout=3)


def _http(server, path, body=None, headers=None):
    connection = _connect(server)
    try:
        connection.request('GET' if body is None else 'POST', path, body=body,
                           headers={'Content-Type': 'application/json'} | (headers or {}))
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _binding(claim):
    return {key: value for key, value in claim.items() if key != 'body_sha256'} | {'lease_token': str(uuid4())}


def _admit(server, binding):
    status, raw = _http(server, '/dentro/admission', _canonical({'version': 1, 'binding': binding}))
    return status, _json(raw)


def _headers(binding, permit):
    return {'X-Dentro-Permit': permit, 'X-Dentro-Request-Id': binding['request_id']}


class IsolatedVisionGatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        provider = GuardedPixelVisionProvider('http://127.0.0.1:1', PINS, keep_alive_seconds=0)
        raw = SCAN.read_bytes()
        cls.intents = ({'intent_id': 'a' * 64, 'physical_key': 'b' * 64},
                       {'intent_id': 'c' * 64, 'physical_key': 'd' * 64})
        cls.pixels = (provider.prepare(raw, 1, TARGET, CONTEXT),
                      provider.prepare(raw, 1, (181, 131, 449, 164), CONTEXT))
        cls.claims = [qualification_claim(intent, pixels) for intent, pixels in zip(cls.intents, cls.pixels)]

    def test_guarded_provider_receives_exact_allowlisted_crops_and_raw_response(self):
        with _upstream() as (url, upstream), qualification_gateway(('127.0.0.1', 0), url, PINS, self.claims) as server:
            provider = GuardedPixelVisionProvider(server.url, PINS, admitted=True, keep_alive_seconds=0)
            intent, pixels = self.intents[0], self.pixels[0]
            permit = provider.admit(intent, uuid4(), pixels)
            self.assertIsInstance(permit, AdmissionPermit)
            self.assertNotIn(permit.secret, repr(permit))
            self.assertNotIn('permit', permit.receipt)
            result = provider.dispatch(pixels, permit)
            self.assertEqual((result['state'], result['transcript']), ('transcribed', '18ª Turma'))
            self.assertEqual(result['raw_response'].encode(), upstream.responses[0])
            self.assertEqual(upstream.requests, [pixels.body])
            self.assertIs(_json(upstream.requests[0])['think'], False)
            self.assertEqual(upstream.calls, ['/api/version', '/api/tags'] * 3 + ['/api/chat'])
            self.assertEqual(server.snapshot(), {'active': False, 'unknown': False, 'started': 1,
                                                 'completed': 1, 'allowlisted': 2})
            self.assertEqual(_http(server, '/dentro/chat', pixels.body, _headers(permit.receipt['binding'], permit.secret))[0], 403)
            self.assertEqual(_admit(server, _binding(self.claims[0]))[1]['decision'], 'held')
            self.assertEqual(len(upstream.requests), 1)

    def test_foreign_bindings_wrong_permits_and_mutated_requests_cannot_start(self):
        with _upstream() as (url, upstream), qualification_gateway(('127.0.0.1', 0), url, PINS, self.claims) as server:
            binding = _binding(self.claims[0])
            for key in ('request_id', 'intent_id', 'physical_key', 'profile_digest', 'target_render_sha256'):
                self.assertEqual(_admit(server, binding | {key: 'f' * 64})[1]['decision'], 'held')
            self.assertEqual(_admit(server, binding | {'page': True})[0], 400)
            self.assertEqual(_admit(server, binding | {'lease_token': 'foreign'})[0], 400)
            _, admission = _admit(server, binding)
            self.assertEqual(_admit(server, _binding(self.claims[1]))[1]['decision'], 'busy')
            body = self.pixels[0].body
            self.assertEqual(_http(server, '/dentro/chat', body, _headers(binding, 'a' * 43))[0], 403)
            self.assertEqual(_http(server, '/dentro/chat', body, _headers(self.claims[1], admission['permit']))[0], 403)
            fields = _headers(binding, admission['permit'])
            for changes in ('prompt', 'model', 'pixels', 'context_tokens'):
                modified = _json(body)
                if changes == 'prompt':
                    modified['messages'][0]['content'] = 'Different prompt'
                elif changes == 'model':
                    modified['model'] = 'foreign:latest'
                elif changes == 'pixels':
                    modified['messages'][0]['images'].reverse()
                else:
                    modified['options']['num_ctx'] = 8192
                with self.subTest(changes=changes):
                    self.assertEqual(_http(server, '/dentro/chat', _canonical(modified), fields)[0], 403)
            self.assertEqual(upstream.requests, [])
            self.assertEqual(_http(server, '/dentro/chat', body, fields)[0], 200)

    def test_frozen_request_checks_are_independent_of_body_digest(self):
        for changes in ('prompt', 'pixels', 'thinking', 'implicit_thinking'):
            body = _json(self.pixels[0].body)
            message = body['messages'][0]
            if changes == 'prompt':
                message['content'] = 'Foreign prompt'
            elif changes == 'pixels':
                message['images'][0] = base64.b64encode(b'foreign image').decode()
            elif changes == 'thinking':
                body['think'] = True
            else:
                body.pop('think', None)
            encoded = _canonical(body)
            claim = self.claims[0] | {'body_sha256': _digest(encoded)}
            with self.subTest(changes=changes), _upstream() as (url, upstream), qualification_gateway(
                    ('127.0.0.1', 0), url, PINS, [claim]) as server:
                binding = _binding(claim)
                permit = _admit(server, binding)[1]['permit']
                self.assertEqual(_http(server, '/dentro/chat', encoded, _headers(binding, permit))[0], 403)
                self.assertEqual(upstream.requests, [])

    def test_expired_permit_does_not_start_and_can_only_be_replaced(self):
        with _upstream() as (url, upstream), qualification_gateway(
                ('127.0.0.1', 0), url, PINS, self.claims, permit_seconds=1) as server:
            binding = _binding(self.claims[0])
            _, first = _admit(server, binding)
            time.sleep(1.02)
            body = self.pixels[0].body
            self.assertEqual(_http(server, '/dentro/chat', body, _headers(binding, first['permit']))[0], 403)
            replacement = _admit(server, binding)[1]['permit']
            self.assertNotEqual(first['permit'], replacement)
            self.assertEqual(_http(server, '/dentro/chat', body, _headers(binding, first['permit']))[0], 403)
            self.assertEqual(upstream.requests, [])
            self.assertEqual(_http(server, '/dentro/chat', body, _headers(binding, replacement))[0], 200)

    def test_disconnected_downstream_keeps_slot_until_upstream_completes(self):
        with _upstream(blocked=True) as (url, upstream), qualification_gateway(
                ('127.0.0.1', 0), url, PINS, self.claims, chat_seconds=3) as server:
            first, second = map(_binding, self.claims)
            permit = _admit(server, first)[1]['permit']
            connection = _connect(server)
            try:
                connection.request('POST', '/dentro/chat', self.pixels[0].body,
                                   headers=_headers(first, permit) | {'Content-Type': 'application/json'})
                self.assertTrue(upstream.entered.wait(2))
                connection.sock.shutdown(socket.SHUT_RDWR)
            finally:
                connection.close()
            self.assertTrue(server.snapshot()['active'])
            self.assertEqual(_admit(server, second)[1]['decision'], 'busy')
            self.assertEqual(len(upstream.requests), 1)
            upstream.release.set()
            deadline = time.monotonic() + 2
            while server.snapshot()['active'] and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(server.snapshot()['completed'], 1)
            permit = _admit(server, second)[1]['permit']
            self.assertEqual(_http(server, '/dentro/chat', self.pixels[1].body, _headers(second, permit))[0], 200)
            self.assertEqual(len(upstream.requests), 2)

    def test_ambiguous_upstream_fences_every_remaining_claim(self):
        for mode in ('disconnect', 'truncated', 'timeout'):
            with self.subTest(mode=mode), _upstream(mode=mode, blocked=mode == 'timeout') as (url, upstream), qualification_gateway(
                    ('127.0.0.1', 0), url, PINS, self.claims, chat_seconds=.5) as server:
                first, second = map(_binding, self.claims)
                permit = _admit(server, first)[1]['permit']
                self.assertEqual(_http(server, '/dentro/chat', self.pixels[0].body, _headers(first, permit))[0], 502)
                self.assertEqual(_admit(server, second)[1]['decision'], 'held')
                self.assertEqual(server.snapshot(), {'active': False, 'unknown': True, 'started': 1,
                                                     'completed': 0, 'allowlisted': 2})
                self.assertEqual(len(upstream.requests), 1)

    def test_only_the_fixed_routes_and_bounded_request_shapes_are_accepted(self):
        with _upstream() as (url, upstream), qualification_gateway(('127.0.0.1', 0), url, PINS, self.claims) as server:
            for method_path, status in (('/api/chat', 404), ('/api/tags?anything=1', 404), ('//api/version', 400)):
                self.assertEqual(_http(server, method_path)[0], status)
            for path in ('/api/version', '/api/tags', '/api/chat'):
                self.assertEqual(_http(server, path, b'{}')[0], 404)
            self.assertEqual(_http(server, '/dentro/admission', b'x' * 4097)[0], 413)
            self.assertEqual(_http(server, '/dentro/admission', b'{"version":1,"version":1}')[0], 400)
            self.assertEqual(_http(server, '/dentro/admission', b'{}', {'Transfer-Encoding': 'chunked'})[0], 400)
            self.assertEqual(_http(server, '/dentro/admission', b'{}', {'X-Large': 'x' * 8192})[0], 431)
            self.assertEqual(_http(server, '/api/version')[0], 200)
            self.assertEqual(_http(server, '/api/tags')[0], 200)
            self.assertEqual(upstream.calls, ['/api/version', '/api/tags'] * 2)

    def test_existing_and_changed_runtime_pins_fail_closed(self):
        with _upstream(mode='model_mismatch') as (url, upstream):
            with self.assertRaises(NativeExtractionError), qualification_gateway(('127.0.0.1', 0), url, PINS, self.claims):
                self.fail('Mismatched Ollama must not expose a gateway')
            self.assertEqual(upstream.requests, [])
        with _upstream() as (url, upstream), qualification_gateway(('127.0.0.1', 0), url, PINS, self.claims) as server:
            binding = _binding(self.claims[0])
            permit = _admit(server, binding)[1]['permit']
            upstream.mode = 'version_mismatch'
            self.assertEqual(_http(server, '/dentro/chat', self.pixels[0].body, _headers(binding, permit))[0], 502)
            self.assertEqual(upstream.requests, [])
            self.assertTrue(server.snapshot()['unknown'])

    def test_only_a_separate_private_literal_bind_is_allowed(self):
        with _upstream() as (url, upstream):
            for bind in (('0.0.0.0', 0), ('8.8.8.8', 0), ('localhost', 0), ('127.0.0.1', upstream.server_port)):
                with self.subTest(bind=bind), self.assertRaises(ValueError), qualification_gateway(bind, url, PINS, self.claims):
                    self.fail('Invalid listen address must fail before opening the gateway')
            self.assertEqual(upstream.calls, [])

    def test_run_wall_rejects_further_requests(self):
        with _upstream() as (url, upstream), qualification_gateway(
                ('127.0.0.1', 0), url, PINS, self.claims, wall_seconds=1.1, chat_seconds=1, permit_seconds=1) as server:
            time.sleep(1.12)
            with self.assertRaises((ConnectionError, http.client.RemoteDisconnected)):
                _admit(server, _binding(self.claims[0]))
            self.assertEqual(upstream.calls, ['/api/version', '/api/tags'])

    def test_http_request_count_and_absolute_ingress_deadline_are_bounded(self):
        with _upstream() as (url, upstream), patch('rebuild.repair.isolated_vision_gateway._MAX_CONNECTIONS', 2), patch(
                'rebuild.repair.isolated_vision_gateway._INGRESS_SECONDS', .2), qualification_gateway(
                ('127.0.0.1', 0), url, PINS, self.claims) as server:
            with socket.create_connection(('127.0.0.1', server.server_port), timeout=2) as connection:
                connection.sendall(b'GET /api/version HTTP/1.1\r\nHost: ')
                deadline = time.monotonic() + .5
                while time.monotonic() < deadline:
                    try:
                        connection.sendall(b'x')
                    except OSError:
                        break
                    time.sleep(.03)
                try:
                    self.assertEqual(connection.recv(1), b'')
                except ConnectionResetError:
                    pass
            self.assertEqual(_http(server, '/api/version')[0], 200)
            with self.assertRaises((ConnectionError, http.client.RemoteDisconnected)):
                _http(server, '/api/version')
            self.assertEqual(upstream.calls, ['/api/version', '/api/tags', '/api/version'])

    def test_teardown_drains_upstream_before_releasing_gateway_context(self):
        with _upstream(blocked=True) as (url, upstream), ThreadPoolExecutor(max_workers=1) as pool:
            with qualification_gateway(('127.0.0.1', 0), url, PINS, self.claims, chat_seconds=.5) as server:
                binding = _binding(self.claims[0])
                permit = _admit(server, binding)[1]['permit']
                pending = pool.submit(_http, server, '/dentro/chat', self.pixels[0].body, _headers(binding, permit))
                self.assertTrue(upstream.entered.wait(2))
                self.assertTrue(server.snapshot()['active'])
            self.assertFalse(server.snapshot()['active'])
            self.assertTrue(server.snapshot()['unknown'])
            self.assertEqual(pending.result(timeout=1)[0], 502)


if __name__ == '__main__':
    unittest.main()
