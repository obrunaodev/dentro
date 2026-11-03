"""Serialize local inference and release model memory before another workload runs."""
import json
import errno
import os
import subprocess
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .gpu_lock import GPUBusy, gpu_lease

_shutdown = threading.Event()


def ollama_request(path, payload=None, timeout=300, base=None):
    """Call the configured local inference server with bounded JSON responses."""
    base = os.environ['DENTRO_INFERENCE_UPSTREAM'] if base is None else base
    if not isinstance(base, str) or not base.startswith(('http://', 'https://')):
        raise ValueError('Invalid inference upstream')
    base = base.rstrip('/')
    data = None if payload is None else json.dumps(payload).encode()
    request = Request(base + path, data=data, headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=timeout) as response:
        body = response.read(8 * 1024 * 1024 + 1)
    if len(body) > 8 * 1024 * 1024:
        raise ValueError('Inference response exceeded its size limit')
    return json.loads(body)


def release_models():
    """Unload idle Ollama models under the shared admission lock and confirm memory release."""
    upstreams = [os.environ['DENTRO_INFERENCE_UPSTREAM']]
    auxiliary = os.environ.get('DENTRO_INFERENCE_AUXILIARY_UPSTREAM')
    if auxiliary and auxiliary not in upstreams:
        upstreams.append(auxiliary)
    for base in upstreams:
        try:
            models = ollama_request('/api/ps', base=base)['models']
        except URLError as error:
            # A stopped optional server has no resident models; unknown failures still block admission.
            if base == auxiliary and isinstance(error.reason, OSError) and error.reason.errno == errno.ECONNREFUSED:
                print('Optional model server is stopped; continuing GPU capacity checks', flush=True)
                continue
            raise
        for model in models:
            ollama_request('/api/generate', {'model': model['name'], 'keep_alive': 0, 'stream': False}, base=base)
        deadline = time.monotonic() + 30
        while ollama_request('/api/ps', base=base)['models']:
            if time.monotonic() >= deadline:
                raise GPUBusy('O modelo anterior ainda está liberando a memória da GPU.')
            time.sleep(.2)


def wait_capacity(timeout=120, device=None):
    """Wait rather than starting when memory or observed GPU activity exceeds configured limits."""
    if device is not None and (type(device) is not int or device < 0):
        raise ValueError('Invalid physical GPU index')
    deadline = time.monotonic() + timeout
    minimum = int(os.environ.get('DENTRO_GPU_MIN_FREE_MIB', '26000')) if device is None else 4096
    maximum = int(os.environ.get('DENTRO_GPU_MAX_UTILIZATION', '20'))
    while True:
        raw = subprocess.check_output(['nvidia-smi', '--query-gpu=memory.free,utilization.gpu',
                                       '--format=csv,noheader,nounits'], timeout=10, text=True)
        devices = [tuple(int(value.strip()) for value in line.split(',')) for line in raw.strip().splitlines()]
        if not devices or any(len(device) != 2 for device in devices):
            raise ValueError('Invalid GPU capacity report')
        if device is not None:
            if device >= len(devices):
                raise ValueError('Physical GPU is unavailable')
            devices = [devices[device]]
        if sum(device[0] for device in devices) >= minimum and all(device[1] <= maximum for device in devices):
            return
        if time.monotonic() >= deadline:
            raise GPUBusy('GPU sem capacidade livre suficiente; tente novamente após o trabalho atual.')
        time.sleep(1)


def validate_inference(payload):
    """Reject streaming or unbounded requests before acquiring GPU resources."""
    if (not isinstance(payload, dict) or not isinstance(payload.get('model'), str)
            or not isinstance(payload.get('messages'), list) or payload.get('stream') is not False):
        raise ValueError('Only bounded non-streaming chat requests are supported')
    options = payload.get('options', {})
    if not isinstance(options, dict) or type(options.get('num_ctx')) is not int or not 1024 <= options['num_ctx'] <= 32768:
        raise ValueError('Invalid inference context limit')


def infer(payload):
    """Hold exclusive admission through inference and confirmed model unloading."""
    validate_inference(payload)
    root = os.environ.get('DENTRO_GPU_LOCK_DIR', '/gpu-admission')
    with gpu_lease(root):
        if _shutdown.is_set():
            raise GPUBusy('Inference gateway is stopping')
        release_models()
        wait_capacity()
        if _shutdown.is_set():
            raise GPUBusy('Inference gateway is stopping')
        try:
            for attempt in range(2):
                result = ollama_request('/api/chat', {**payload, 'keep_alive': 0})
                message = result.get('message') if isinstance(result, dict) else None
                if (isinstance(message, dict) and isinstance(message.get('content'), str)
                        and message['content'].strip()) or isinstance(result, dict) and result.get('done_reason') == 'length':
                    return result
                # An empty completion cannot answer the user; retry once while retaining GPU admission.
                print(f'Empty Ollama completion; attempt={attempt + 1}; reason={result.get("done_reason") if isinstance(result, dict) else "invalid_json"}', flush=True)
                release_models()
            raise ValueError('Ollama returned empty completions twice')
        finally:
            release_models()


def _batch_timeout_seconds():
    seconds = int(os.environ.get('DENTRO_INFERENCE_BATCH_SECONDS', '90'))
    # PDF clients allow 300 seconds; retain time for unloading and the response.
    if not 30 <= seconds <= 270:
        raise ValueError('Inference batch deadline must be between 30 and 270 seconds')
    return seconds


def infer_batch(payloads):
    """Reuse one loaded model for at most two requests, then release shared GPU capacity."""
    if not isinstance(payloads, list) or not 1 <= len(payloads) <= 2:
        raise ValueError('Inference batches require one or two requests')
    for payload in payloads:
        validate_inference(payload)
    if len({payload['model'] for payload in payloads}) != 1:
        raise ValueError('Inference batch models must match')
    budget = _batch_timeout_seconds()
    with gpu_lease(os.environ.get('DENTRO_GPU_LOCK_DIR', '/gpu-admission')):
        if _shutdown.is_set():
            raise GPUBusy('Inference gateway is stopping')
        release_models()
        wait_capacity()
        if _shutdown.is_set():
            raise GPUBusy('Inference gateway is stopping')
        deadline = time.monotonic() + budget
        results = []
        try:
            for payload in payloads:
                if _shutdown.is_set():
                    results.append({'error_kind': 'unavailable', 'error': 'Inference gateway is stopping'})
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    results.append({'error_kind': 'unavailable', 'error': 'Batch time budget exhausted'})
                    continue
                try:
                    response = ollama_request('/api/chat', {**payload, 'keep_alive': 60}, timeout=remaining)
                    results.append({'response': response})
                except (OSError, URLError) as error:
                    results.append({'error_kind': 'unavailable', 'error': type(error).__name__})
                except ValueError:
                    results.append({'error_kind': 'invalid_response', 'error': 'Invalid inference response JSON'})
            return results
        finally:
            # Reuse is scoped to this lease. Never leave VRAM reserved for the next batch.
            release_models()


class InferenceServer(ThreadingHTTPServer):
    # The standard server uses daemon handlers, which can exit before CUDA cleanup.
    daemon_threads = False


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != '/health':
            return self.send_error(404)
        self._send(200, {'status': 'ok', 'queued': len(list(Path(os.environ.get('DENTRO_GPU_LOCK_DIR', '/gpu-admission')).glob('*.ticket')))})

    def do_POST(self):
        if self.path not in ('/api/chat', '/api/chat-batch'):
            return self.send_error(404)
        try:
            length = int(self.headers.get('Content-Length', '0'))
            limit = 8 * 1024 * 1024 if self.path == '/api/chat-batch' else 4 * 1024 * 1024
            if not 0 < length <= limit:
                raise ValueError('Invalid inference request size')
            payload = json.loads(self.rfile.read(length))
            if self.path == '/api/chat-batch':
                if not isinstance(payload, dict) or not isinstance(payload.get('requests'), list):
                    raise ValueError('Invalid inference batch envelope')
                result = {'results': infer_batch(payload['requests'])}
            else:
                result = infer(payload)
            self._send(200, result)
        except GPUBusy as error:
            self._send(503, {'error': str(error), 'retry_after': 30})
        except TimeoutError:
            self._send(504, {'error': 'Inference exceeded its response deadline'})
        except HTTPError as error:
            status = error.code
            error.close()
            print(f'Ollama request failed: HTTP {status}', flush=True)
            self._send(503 if status == 503 else 502, {'error': 'Ollama request failed'})
        except (ValueError, OSError, URLError, subprocess.SubprocessError) as error:
            print(f'Inference gateway failed: {type(error).__name__}', flush=True)
            self._send(502, {'error': type(error).__name__})

    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def main():
    """Stop accepting work on SIGTERM while active handlers unload models before exiting."""
    _batch_timeout_seconds()
    with InferenceServer(('0.0.0.0', 8001), Handler) as server:
        def stop(*_):
            _shutdown.set()
            # HTTPServer.shutdown must run outside the serve_forever thread.
            threading.Thread(target=server.shutdown, daemon=True).start()
        signal.signal(signal.SIGTERM, stop)
        server.serve_forever()


if __name__ == '__main__':
    main()
