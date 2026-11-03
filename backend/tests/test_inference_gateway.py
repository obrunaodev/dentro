import json
import os
import tempfile
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

from runtime.inference_gateway import Handler, InferenceServer, infer, infer_batch, wait_capacity, _batch_timeout_seconds
from runtime.gpu_lock import GPUBusy
from runtime.gpu_worker_adapter import guarded


class OllamaFixture(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_json({'models': [{'name': name} for name in self.server.models]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append((self.path, body))
        if self.path == '/api/generate':
            self.server.models.remove(body['model'])
            return self.send_json({'done': True})
        if self.server.chat_failures:
            self.send_response(self.server.chat_failures.pop(0)); self.end_headers()
            return
        self.server.models.append(body['model'])
        self.server.chat_started.set()
        self.server.chat_release.wait(10)
        if self.server.empty_responses:
            self.server.empty_responses -= 1
            result = {'message': {'content': ''}, 'done': True, 'done_reason': 'stop'}
        else:
            result = {'message': {'content': 'Resposta [1].'}, 'done': True}
        self.server.models.remove(body['model'])
        self.send_json(result)

    def send_json(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(body)

    def log_message(self, *_):
        pass


class InferenceGatewayTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        binary = self.folder / 'nvidia-smi'
        binary.write_text('#!/bin/sh\nprintf "18000, 0\\n18000, 0\\n"\n'); binary.chmod(0o700)
        self.server = HTTPServer(('127.0.0.1', 0), OllamaFixture)
        self.server.models, self.server.calls = ['old-model'], []
        self.server.empty_responses = 0
        self.server.chat_failures = []
        self.server.chat_started = threading.Event()
        self.server.chat_release = threading.Event()
        self.server.chat_release.set()
        thread = threading.Thread(target=self.server.serve_forever, daemon=True); thread.start()
        self.addCleanup(self.server.server_close); self.addCleanup(thread.join); self.addCleanup(self.server.shutdown)
        environment = patch.dict(os.environ, {'DENTRO_GPU_LOCK_DIR': str(self.folder / 'queue'),
            'DENTRO_INFERENCE_UPSTREAM': f'http://127.0.0.1:{self.server.server_port}',
            'PATH': str(self.folder) + os.pathsep + os.environ['PATH']})
        environment.start(); self.addCleanup(environment.stop)

    def test_prior_models_are_unloaded_and_the_requested_model_does_not_remain_resident(self):
        result = infer({'model': 'new-model', 'messages': [], 'stream': False, 'keep_alive': -1, 'options': {'num_ctx': 8192}})
        self.assertEqual(result['message']['content'], 'Resposta [1].')
        self.assertEqual(self.server.calls[0], ('/api/generate', {'model': 'old-model', 'keep_alive': 0, 'stream': False}))
        self.assertEqual(self.server.calls[1][1]['keep_alive'], 0)
        self.assertEqual(self.server.models, [])
        self.assertEqual(list((self.folder / 'queue').glob('*.ticket')), [])

    def test_two_page_batch_reuses_model_within_one_lease_and_unloads_afterward(self):
        payload = {'model': 'new-model', 'messages': [], 'stream': False, 'options': {'num_ctx': 8192}}
        results = infer_batch([payload, payload])
        self.assertEqual(len(results), 2)
        self.assertTrue(all(result['response']['message']['content'] for result in results))
        chats = [body for path, body in self.server.calls if path == '/api/chat']
        self.assertEqual([body['keep_alive'] for body in chats], [60, 60])
        self.assertEqual(self.server.models, [])
        self.assertEqual(list((self.folder / 'queue').glob('*.ticket')), [])

    def test_batch_limit_and_model_mismatch_fail_before_gpu_admission(self):
        payload = {'model': 'new-model', 'messages': [], 'stream': False, 'options': {'num_ctx': 8192}}
        for batch in ([], [payload] * 3, [payload, {**payload, 'model': 'different'}]):
            with self.subTest(batch=batch), self.assertRaises(ValueError):
                infer_batch(batch)
        self.assertEqual(self.server.calls, [])

    def test_larger_configured_batch_budget_preserves_cleanup(self):
        payload = {'model': 'new-model', 'messages': [], 'stream': False, 'options': {'num_ctx': 8192}}
        with patch.dict(os.environ, {'DENTRO_INFERENCE_BATCH_SECONDS': '240'}):
            self.assertEqual(_batch_timeout_seconds(), 240)
            results = infer_batch([payload, payload])
        self.assertTrue(all('response' in result for result in results))
        self.assertEqual(self.server.models, [])
        self.assertEqual(list((self.folder / 'queue').glob('*.ticket')), [])

    def test_invalid_batch_budget_fails_before_gpu_admission(self):
        payload = {'model': 'new-model', 'messages': [], 'stream': False, 'options': {'num_ctx': 8192}}
        for value in ('29', '271', 'invalid', ''):
            with self.subTest(value=value), patch.dict(os.environ, {'DENTRO_INFERENCE_BATCH_SECONDS': value}):
                with self.assertRaises(ValueError):
                    infer_batch([payload])
        self.assertEqual(self.server.calls, [])
        self.assertEqual(list((self.folder / 'queue').glob('*.ticket')), [])

    def test_shutdown_waits_for_active_requests_to_finish_and_release_admission(self):
        self.server.chat_release.clear()
        gateway = InferenceServer(('127.0.0.1', 0), Handler)
        serving = threading.Thread(target=gateway.serve_forever, daemon=True)
        serving.start()
        self.addCleanup(gateway.server_close)
        self.addCleanup(gateway.shutdown)
        self.addCleanup(self.server.chat_release.set)
        results = []
        def request():
            payload = {'model': 'new-model', 'messages': [], 'stream': False, 'options': {'num_ctx': 8192}}
            message = Request(f'http://127.0.0.1:{gateway.server_port}/api/chat',
                              data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
            with urlopen(message, timeout=10) as response:
                results.append(json.load(response))
        client = threading.Thread(target=request, daemon=True)
        client.start()
        self.assertTrue(self.server.chat_started.wait(2))
        gateway.shutdown()
        closed = threading.Event()
        def close():
            gateway.server_close()
            closed.set()
        closing = threading.Thread(target=close, daemon=True)
        closing.start()
        self.assertFalse(closed.wait(.05))
        self.server.chat_release.set()
        client.join(2)
        closing.join(2)
        serving.join(2)
        self.assertTrue(closed.is_set())
        self.assertEqual(results[0]['message']['content'], 'Resposta [1].')
        self.assertEqual(self.server.models, [])
        self.assertEqual(list((self.folder / 'queue').glob('*.ticket')), [])

    def test_stopping_gateway_does_not_start_new_model_work(self):
        from runtime.inference_gateway import _shutdown
        payload = {'model': 'new-model', 'messages': [], 'stream': False, 'options': {'num_ctx': 8192}}
        _shutdown.set()
        try:
            with self.assertRaises(GPUBusy):
                infer(payload)
            with self.assertRaises(GPUBusy):
                infer_batch([payload])
            self.assertEqual(self.server.calls, [])
            self.assertEqual(list((self.folder / 'queue').glob('*.ticket')), [])
        finally:
            _shutdown.clear()

    def test_batch_transport_failure_does_not_discard_other_response_or_keep_gpu_lease(self):
        self.server.chat_failures = [503]
        payload = {'model': 'new-model', 'messages': [], 'stream': False, 'options': {'num_ctx': 8192}}
        results = infer_batch([payload, payload])
        self.assertEqual(results[0]['error_kind'], 'unavailable')
        self.assertIn('response', results[1])
        self.assertEqual(self.server.models, [])
        self.assertEqual(list((self.folder / 'queue').glob('*.ticket')), [])

    def test_insufficient_memory_does_not_start_inference(self):
        binary = self.folder / 'nvidia-smi'
        binary.write_text('#!/bin/sh\nprintf "1000, 0\\n1000, 0\\n"\n')
        with self.assertRaises(GPUBusy):
            wait_capacity(timeout=.01)
        self.assertEqual(self.server.calls, [])

    def test_extraction_capacity_only_considers_its_physical_gpu(self):
        binary = self.folder / 'nvidia-smi'
        binary.write_text('#!/bin/sh\nprintf "1000, 95\\n18000, 0\\n"\n')
        wait_capacity(timeout=.01, device=1)
        with self.assertRaises(GPUBusy):
            wait_capacity(timeout=.01, device=0)
        with self.assertRaises(ValueError):
            wait_capacity(timeout=.01, device=2)

    def test_empty_completion_is_retried_without_releasing_gpu_admission(self):
        self.server.empty_responses = 1
        result = infer({'model': 'new-model', 'messages': [], 'stream': False, 'options': {'num_ctx': 8192}})
        self.assertEqual(result['message']['content'], 'Resposta [1].')
        self.assertEqual(sum(path == '/api/chat' for path, _ in self.server.calls), 2)
        self.assertEqual(list((self.folder / 'queue').glob('*.ticket')), [])

    def test_separate_model_servers_release_memory_under_the_same_admission(self):
        auxiliary = HTTPServer(('127.0.0.1', 0), OllamaFixture)
        auxiliary.models, auxiliary.calls, auxiliary.empty_responses = ['other-workload-model'], [], 0
        auxiliary.chat_failures = []
        thread = threading.Thread(target=auxiliary.serve_forever, daemon=True); thread.start()
        self.addCleanup(auxiliary.server_close); self.addCleanup(thread.join); self.addCleanup(auxiliary.shutdown)
        with patch.dict(os.environ, {'DENTRO_INFERENCE_AUXILIARY_UPSTREAM': f'http://127.0.0.1:{auxiliary.server_port}'}):
            infer({'model': 'new-model', 'messages': [], 'stream': False, 'options': {'num_ctx': 8192}})
        self.assertEqual(auxiliary.models, [])
        self.assertEqual(self.server.models, [])
        self.assertEqual(auxiliary.calls[0][1]['model'], 'other-workload-model')

    def test_repeated_empty_completions_fail_after_one_retry_and_release_admission(self):
        self.server.empty_responses = 2
        with self.assertRaisesRegex(ValueError, 'empty completions twice'):
            infer({'model': 'new-model', 'messages': [], 'stream': False, 'options': {'num_ctx': 8192}})
        self.assertEqual(sum(path == '/api/chat' for path, _ in self.server.calls), 2)
        self.assertEqual(list((self.folder / 'queue').glob('*.ticket')), [])

    def test_stopped_optional_server_does_not_block_the_primary_model(self):
        with socket.socket() as stopped:
            stopped.bind(('127.0.0.1', 0))
            base = f'http://127.0.0.1:{stopped.getsockname()[1]}'
            with patch.dict(os.environ, {'DENTRO_INFERENCE_AUXILIARY_UPSTREAM': base}):
                result = infer({'model': 'new-model', 'messages': [], 'stream': False,
                                'options': {'num_ctx': 8192}})
        self.assertEqual(result['message']['content'], 'Resposta [1].')
        self.assertEqual(self.server.models, [])

    def test_stopped_primary_server_still_blocks_inference(self):
        from urllib.error import URLError
        with socket.socket() as stopped:
            stopped.bind(('127.0.0.1', 0))
            base = f'http://127.0.0.1:{stopped.getsockname()[1]}'
            with patch.dict(os.environ, {'DENTRO_INFERENCE_UPSTREAM': base}):
                with self.assertRaises(URLError):
                    infer({'model': 'new-model', 'messages': [], 'stream': False,
                           'options': {'num_ctx': 8192}})
        self.assertEqual(self.server.calls, [])

    def test_unknown_capacity_fails_closed(self):
        binary = self.folder / 'nvidia-smi'; binary.write_text('#!/bin/sh\nprintf "N/A\\n"\n')
        with self.assertRaises(ValueError):
            wait_capacity(timeout=.01)
        self.assertEqual(self.server.calls, [])

    def test_streaming_or_unbounded_requests_cannot_bypass_admission(self):
        for payload in ({'model': 'x', 'messages': [], 'stream': True},
                        {'model': 'x', 'messages': [], 'stream': False, 'options': {'num_ctx': 999999}}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                infer(payload)
        self.assertEqual(self.server.calls, [])

    def test_external_worker_unloads_models_and_releases_its_ticket_on_failure(self):
        @guarded
        def job():
            self.assertEqual(self.server.models, [])
            self.assertEqual(len(list((self.folder / 'queue').glob('*.ticket'))), 1)
            raise RuntimeError('generation failed')
        with self.assertRaisesRegex(RuntimeError, 'generation failed'):
            job()
        self.assertEqual(list((self.folder / 'queue').glob('*.ticket')), [])
