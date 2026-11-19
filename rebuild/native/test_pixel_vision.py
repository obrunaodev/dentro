"""Actual Poppler renders and local HTTP-boundary tests, with no model inference."""
import base64
import copy
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import http.client
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
import socket
import subprocess

from PIL import Image
from rebuild.native.adapter import NativeExtractionError
from rebuild.native.pixel_vision import PixelVisionProvider, PROMPT, _canonical, _digest, _request, _BoundaryError
from rebuild.repair.verification_binding import payload, profile

ROOT = Path(__file__).resolve().parents[2]
SCAN = ROOT / 'tests/fixtures/collectors/scanned_official_act.pdf'
NATIVE = ROOT / 'tests/fixtures/collectors/mg_two_pages.pdf'
TARGET, CONTEXT = (180, 130, 450, 165), (100, 110, 500, 185)
PINS = {'runtime': {'image_id': 'sha256:' + '1' * 64, 'backend': 'ollama', 'version': '0.40.13'},
        'model': {'name': 'qwen-test:fixture', 'manifest_sha256': '2' * 64, 'config_sha256': '3' * 64,
                  'artifacts': [{'role': 'model', 'sha256': '4' * 64, 'bytes': 1234},
                                {'role': 'projector', 'sha256': '5' * 64, 'bytes': 5678}]}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.calls.append(self.path)
        if self.server.mode == 'slow_close_body':
            try:
                self.send_response(200)
                self.send_header('Content-Length', '2')
                self.end_headers()
                time.sleep(.2)
                self.wfile.write(b'{')
                self.wfile.flush()
                time.sleep(1)
                self.wfile.write(b'}')
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if self.server.mode == 'trickle_headers':
            try:
                for byte in b'HTTP/1.0 200 OK\r\nContent-Length: 2\r\n\r\n{}':
                    self.connection.sendall(bytes([byte]))
                    time.sleep(.04)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if self.server.mode == 'slow_metadata':
            time.sleep(.8)
        result = {'version': '0.40.13'} if self.path == '/api/version' else {
            'models': [{'name': PINS['model']['name'], 'digest': PINS['model']['manifest_sha256']}]}
        if self.server.mode == 'version_mismatch' and self.path == '/api/version':
            result['version'] = '0.0.0'
        if self.server.mode == 'model_mismatch' and self.path == '/api/tags':
            result['models'][0]['digest'] = '0' * 64
        self.respond(json.dumps(result).encode())

    def do_POST(self):
        self.server.calls.append(self.path)
        if self.server.mode == 'blocked_upload':
            time.sleep(.8)
            return
        self.server.requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
        literal = json.dumps({'transcript': self.server.transcript}, ensure_ascii=False)
        result = {'model': PINS['model']['name'], 'done': True, 'done_reason': 'stop', 'eval_count': 8,
                  'message': {'role': 'assistant', 'content': literal}}
        mode = self.server.mode
        if mode == 'refusal':
            result['message']['content'] = '{"transcript": null}'
        if mode == 'markdown':
            result['message']['content'] = '```json\n' + literal + '\n```'
        if mode == 'length':
            result['done_reason'] = 'length'
        if mode == 'default_thinking' and self.server.requests[-1].get('think') is not False:
            result.update(done_reason='length', eval_count=256)
            result['message'] = {'role': 'assistant', 'content': '', 'thinking': 'Examining the crop'}
        if mode == 'foreign_generation':
            result['model'] = 'foreign:latest'
        if mode == 'whitespace':
            result['message']['content'] = json.dumps({'transcript': ' 18ª\nTurma '}, ensure_ascii=False)
        if mode == 'busy':
            return self.respond(b'{"error":"busy"}', status=503)
        if mode == 'oversized':
            return self.respond(b'x' * 4097)
        if mode == 'malformed':
            return self.respond(b'{broken')
        if mode == 'invalid_utf8':
            return self.respond(b'\xff\xfeinvalid')
        raw = json.dumps(result, ensure_ascii=False).encode()
        self.server.responses.append(raw)
        if mode == 'truncated':
            return self.respond(raw[:30], declared=len(raw))
        self.respond(raw)

    def respond(self, raw, status=200, declared=None):
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw) if declared is None else declared))
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass


@contextmanager
def endpoint(mode='valid', *, transcript='18ª Turma'):
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    server.transcript = transcript
    server.mode, server.calls, server.requests, server.responses = mode, [], [], []
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.01), daemon=True)
    thread.start()
    try:
        yield 'http://127.0.0.1:' + str(server.server_port), server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


class PixelVisionTests(unittest.TestCase):
    def test_actual_scan_crops_bind_exact_source_pixels_and_frozen_core_contract(self):
        raw = SCAN.read_bytes()
        with endpoint() as (url, server):
            worker = PixelVisionProvider(url, PINS, admitted=True)
            identity = profile(worker.profile())
            result = worker.transcribe(raw, 1, TARGET, CONTEXT)
            self.assertEqual(result['state'], 'transcribed')
            self.assertEqual(result['transcript'], '18ª Turma')
            self.assertEqual(result['raw_response'].encode(), server.responses[0])
            self.assertEqual(result['document_sha256'], hashlib.sha256(raw).hexdigest())
            self.assertEqual(server.calls, ['/api/version', '/api/tags', '/api/chat'])
            self.assertEqual(set(server.requests[0]), {'model', 'stream', 'format', 'keep_alive', 'options', 'messages', 'think'})
            self.assertIs(server.requests[0]['think'], False)
            message = server.requests[0]['messages'][0]
            self.assertEqual(set(message), {'role', 'content', 'images'})
            self.assertEqual(message['content'], PROMPT)
            self.assertNotIn('18ª', message['content'])
            for image, kind in zip(message['images'], ('target', 'context')):
                png = base64.b64decode(image, validate=True)
                self.assertEqual(hashlib.sha256(png).hexdigest(), result[kind]['render_sha256'])
                with Image.open(io.BytesIO(png)) as decoded:
                    self.assertEqual(decoded.size, (result[kind]['width_px'], result[kind]['height_px']))
            clean = payload(result, {'content_digest': result['document_sha256'], 'page': 1},
                            {'target': list(TARGET), 'context': list(CONTEXT)}, identity, (595.28, 841.89))
            self.assertNotIn('accepted', clean)
            self.assertEqual(result, worker.transcribe(raw, 1, TARGET, CONTEXT))

    def test_literal_profile_uses_output_budget_without_reclassifying_old_profiles(self):
        with endpoint('default_thinking') as (url, server):
            worker = PixelVisionProvider(url, PINS, admitted=True)
            current = profile(worker.profile())
            result = worker.transcribe(SCAN.read_bytes(), 1, TARGET, CONTEXT)
            self.assertEqual((result['state'], result['transcript']), ('transcribed', '18ª Turma'))
            self.assertIs(server.requests[0]['think'], False)
            self.assertIs(current['options']['think'], False)
            previous = {key: value for key, value in current.items() if key != 'profile_digest'}
            previous['options'] = {key: value for key, value in current['options'].items() if key != 'think'}
            previous['profile_digest'] = _digest(_canonical(previous))
            self.assertEqual(profile(previous), previous)
            self.assertNotEqual(previous['profile_digest'], result['profile_digest'])

    def test_operator_admission_defaults_to_zero_http_calls(self):
        with endpoint() as (url, server):
            result = PixelVisionProvider(url, PINS).transcribe(NATIVE.read_bytes(), 1, TARGET, CONTEXT)
            self.assertEqual((result['state'], result['transcript'], server.calls), ('unavailable', None, []))
            self.assertEqual(result['issues'], [{'code': 'runtime_not_admitted'}])

    def test_one_entry_cache_reuses_physical_render_and_evicts_changed_exact_bytes(self):
        launches = []
        original = subprocess.Popen
        def launch(command, *args, **kwargs):
            if command[0].endswith('/pdftoppm') and '-v' not in command:
                launches.append(command)
            return original(command, *args, **kwargs)
        with endpoint() as (url, server), patch('rebuild.native.adapter.subprocess.Popen', side_effect=launch):
            worker = PixelVisionProvider(url, PINS, admitted=True)
            raw = NATIVE.read_bytes()
            first = worker.transcribe(raw, 1, TARGET, CONTEXT)
            self.assertEqual(first, worker.transcribe(raw, 1, TARGET, CONTEXT))
            self.assertEqual(len(launches), 1)
            changed = worker.transcribe(raw + b'\n% altered exact source bytes\n', 1, TARGET, CONTEXT)
            self.assertNotEqual(first['document_sha256'], changed['document_sha256'])
            self.assertEqual(len(launches), 2)
            worker.transcribe(raw, 2, TARGET, CONTEXT)
            worker.transcribe(raw, 1, TARGET, CONTEXT)
            self.assertEqual(len(launches), 4)
            self.assertEqual(len(server.requests), 5)

    def test_runtime_and_manifest_pins_fence_inference(self):
        for mode in ('version_mismatch', 'model_mismatch'):
            with self.subTest(mode=mode), endpoint(mode) as (url, server):
                result = PixelVisionProvider(url, PINS, admitted=True).transcribe(NATIVE.read_bytes(), 1, TARGET, CONTEXT)
                self.assertEqual(result['state'], 'unavailable')
                self.assertNotIn('/api/chat', server.calls)
                self.assertEqual(result['raw_response'], '')
                self.assertIn('pin_mismatch', result['issues'][0]['code'])

    def test_unreadable_and_invalid_generation_retain_raw_without_support(self):
        for mode in ('refusal', 'markdown', 'length', 'foreign_generation', 'malformed'):
            with self.subTest(mode=mode), endpoint(mode) as (url, server):
                result = PixelVisionProvider(url, PINS, admitted=True).transcribe(NATIVE.read_bytes(), 1, TARGET, CONTEXT)
                self.assertEqual((result['state'], result['transcript']), ('unresolved', None))
                self.assertTrue(result['issues'])
                self.assertEqual(result['raw_response'].encode(), server.responses[0] if server.responses else b'{broken')

    def test_literal_whitespace_is_preserved_without_markdown_cleanup(self):
        with endpoint('whitespace') as (url, _):
            result = PixelVisionProvider(url, PINS, admitted=True).transcribe(NATIVE.read_bytes(), 1, TARGET, CONTEXT)
            self.assertEqual(result['transcript'], ' 18ª\nTurma ')

    def test_busy_truncation_and_output_cap_are_explicit_unavailable(self):
        for mode, code in [('busy', 'http_503'), ('truncated', 'truncated_response'), ('oversized', 'response_byte_limit')]:
            with self.subTest(mode=mode), endpoint(mode) as (url, _):
                result = PixelVisionProvider(url, PINS, admitted=True).transcribe(NATIVE.read_bytes(), 1, TARGET, CONTEXT)
                self.assertEqual((result['state'], result['transcript']), ('unavailable', None))
                self.assertEqual(result['issues'][0]['code'], code)
                self.assertLessEqual(len(result['raw_response'].encode()), 4096)

    def test_oversized_and_invalid_utf8_capture_preserves_bounded_exact_bytes(self):
        for mode, expected, encoding, scope in [('oversized', b'x' * 4096, 'utf-8', 'bounded_prefix'),
                ('invalid_utf8', b'\xff\xfeinvalid', 'base64', 'complete_response')]:
            with self.subTest(mode=mode), endpoint(mode) as (url, _):
                result = PixelVisionProvider(url, PINS, admitted=True).transcribe(NATIVE.read_bytes(), 1, TARGET, CONTEXT)
                capture = next(issue['response_capture'] for issue in result['issues'] if 'response_capture' in issue)
                self.assertEqual((capture['captured_bytes'], capture['captured_sha256'], capture['scope'], capture['encoding']),
                                 (len(expected), hashlib.sha256(expected).hexdigest(), scope, encoding))
                if encoding == 'base64':
                    self.assertEqual(base64.b64decode(capture['data_base64'], validate=True), expected)
                    self.assertEqual(result['raw_response'], '')
                else:
                    self.assertEqual(result['raw_response'].encode(), expected)
                    self.assertNotIn('data_base64', capture)
                self.assertIsNone(result['transcript'])

    def test_one_global_deadline_stops_slow_metadata_before_inference(self):
        with endpoint('slow_metadata') as (url, server):
            self.assert_metadata_deadline(url, server)

    def test_absolute_deadline_also_bounds_continuously_trickled_headers(self):
        with endpoint('trickle_headers') as (url, server):
            self.assert_metadata_deadline(url, server)

    def assert_metadata_deadline(self, url, server):
        raw=NATIVE.read_bytes()
        provider=PixelVisionProvider(url, PINS, admitted=True, deadline_seconds=10)
        # A real cached render keeps the short test focused on the HTTP deadline.
        provider._prepare(raw, 1, TARGET, CONTEXT)
        with patch.object(provider,'_seconds',.6):
            start = time.monotonic()
            result = provider.transcribe(raw, 1, TARGET, CONTEXT)
            self.assertLess(time.monotonic() - start, 1.1)
        self.assertEqual(result['state'], 'unavailable')
        self.assertTrue(server.calls, 'Transport must have reached the metadata request')
        self.assertNotIn('/api/chat', server.calls)

    def test_connect_and_blocked_upload_share_the_same_absolute_deadline(self):
        original = http.client.HTTPConnection.connect
        def connect(connection):
            original(connection)
            connection.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            time.sleep(.2)
        with endpoint('blocked_upload') as (_, server), patch('http.client.HTTPConnection.connect', new=connect):
            start = time.monotonic()
            with self.assertRaises(_BoundaryError):
                _request(('http', '127.0.0.1', server.server_port), '/api/chat', b'x' * (1024 * 1024), start + .35, 4096)
            self.assertLess(time.monotonic() - start, .5)

    def test_http10_response_owned_socket_remains_deadline_bound_after_headers(self):
        with endpoint('slow_close_body') as (_, server):
            start = time.monotonic()
            with self.assertRaises(_BoundaryError) as captured:
                _request(('http', '127.0.0.1', server.server_port), '/api/version', None, start + .4, 4096)
            self.assertLess(time.monotonic() - start, .65)
            self.assertEqual(captured.exception.raw, b'{')
            self.assertTrue(captured.exception.truncated)

    def test_endpoint_scope_and_configuration_are_validated_without_io(self):
        for url in ('http://example.com:11434', 'http://8.8.8.8:80', 'http://127.0.0.1',
                    'http://127.0.0.1:80/api/chat', 'http://user:secret@127.0.0.1:80',
                    'http://127.0.0.1:80?x=1', 'file:///tmp/model', 'http://169.254.169.254:80'):
            with self.subTest(url=url), self.assertRaises(NativeExtractionError):
                PixelVisionProvider(url, PINS)
        for options in ({'admitted': 1}, {'keep_alive_seconds': 301}, {'deadline_seconds': 91}, {'deadline_seconds': True}):
            with self.subTest(options=options), self.assertRaises(NativeExtractionError):
                PixelVisionProvider('http://127.0.0.1:11434', PINS, **options)
        bad = copy.deepcopy(PINS)
        bad['model']['manifest_sha256'] = 'bad'
        with self.assertRaises(NativeExtractionError):
            PixelVisionProvider('http://127.0.0.1:11434', bad)

    def test_invalid_source_page_crop_context_and_pixel_budget_fail_before_http(self):
        with endpoint() as (url, server):
            worker = PixelVisionProvider(url, PINS, admitted=True)
            for raw, page, target, context in [(b'bad', 1, TARGET, CONTEXT), (NATIVE.read_bytes(), 3, TARGET, CONTEXT),
                    (NATIVE.read_bytes(), True, TARGET, CONTEXT), (NATIVE.read_bytes(), 1, (-1, 1, 2, 3), CONTEXT),
                    (NATIVE.read_bytes(), 1, TARGET, (0, 0, 10, 10)),
                    (SCAN.read_bytes(), 1, TARGET, (0, 0, 595, 841))]:
                with self.subTest(page=page, target=target, context=context), self.assertRaises(NativeExtractionError):
                    worker.transcribe(raw, page, target, context)
            self.assertEqual(server.calls, [])


if __name__ == '__main__':
    unittest.main()
