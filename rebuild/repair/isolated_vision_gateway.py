"""Serve exact, operator-pinned D4 pixel crops during isolated Ollama qualification."""
import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import math
import re
import secrets
import socket
from socketserver import TCPServer
import threading
import time

from rebuild.native.adapter import MAX_PAGES, NativeExtractionError
from rebuild.native.pixel_vision import (MAX_CROP_BYTES, MAX_CROP_PIXELS, MAX_RESPONSE, PROMPT,
                                        _BoundaryError, _PreparedPixels, _canonical, _check_runtime, _digest,
                                        _endpoint, _json, _pins, _request)

_ADMISSION = '/dentro/admission'
_CHAT = '/dentro/chat'
_METADATA_LIMITS = {'/api/version': MAX_RESPONSE, '/api/tags': 65536}
_IMAGE_DIGESTS = ('target_render_sha256', 'context_render_sha256')
_DIGESTS = {'document_sha256', 'profile_digest', 'intent_id', 'physical_key', 'request_id', *_IMAGE_DIGESTS}
_CLAIM_KEYS = _DIGESTS | {'page', 'body_sha256'}
_BINDING_KEYS = _DIGESTS | {'page', 'lease_token'}
_MAX_BODY = 2 * (4 * ((MAX_CROP_BYTES + 2) // 3)) + 1024
_MAX_CONNECTIONS = 128
_MAX_CLIENTS = 8
_INGRESS_SECONDS = 5
_PRIVATE_RANGES = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7')))
_SHA = re.compile(r'[a-f0-9]{64}')
_LEASE = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _private(address):
    return address.is_loopback or any(address in network for network in _PRIVATE_RANGES)


def _claim(value):
    if (type(value) is not dict or set(value) != _CLAIM_KEYS
            or type(value['page']) is not int or not 1 <= value['page'] <= MAX_PAGES
            or any(not _matches(_SHA, value[key]) for key in _CLAIM_KEYS - {'page'})):
        raise ValueError('Exact bounded pixel qualification claim required')
    return dict(value)


def qualification_claim(intent, pixels):
    """Pin an exact stored intent and its independently prepared native pixel request."""
    if (type(intent) is not dict or not {'intent_id', 'physical_key'} <= intent.keys()
            or type(pixels) is not _PreparedPixels):
        raise ValueError('Exact stored pixel intent required')
    rendered = pixels.binding
    return _claim({key: rendered[key] for key in ('document_sha256', 'page', 'profile_digest')} | {
        'intent_id': intent['intent_id'], 'physical_key': intent['physical_key'],
        'request_id': _digest(_canonical(rendered)), 'body_sha256': _digest(pixels.body),
        'target_render_sha256': rendered['target']['render_sha256'],
        'context_render_sha256': rendered['context']['render_sha256'],
    })


def _admission_binding(value):
    if (type(value) is not dict or set(value) != {'version', 'binding'}
            or type(value['version']) is not int or value['version'] != 1):
        raise _ClientError(400)
    binding = value['binding']
    if (type(binding) is not dict or set(binding) != _BINDING_KEYS
            or type(binding['page']) is not int or not 1 <= binding['page'] <= MAX_PAGES
            or any(not _matches(_SHA, binding[key]) for key in _DIGESTS)
            or not _matches(_LEASE, binding['lease_token'])):
        raise _ClientError(400)
    return binding


def _png_digest(value):
    if not isinstance(value, str) or len(value) > 4 * ((MAX_CROP_BYTES + 2) // 3):
        raise ValueError('Bounded PNG required')
    raw = base64.b64decode(value, validate=True)
    if not 33 <= len(raw) <= MAX_CROP_BYTES or raw[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR':
        raise ValueError('Bounded PNG required')
    width, height = (int.from_bytes(raw[offset:offset + 4], 'big') for offset in (16, 20))
    if not 0 < width * height <= MAX_CROP_PIXELS:
        raise ValueError('Bounded PNG geometry required')
    return _digest(raw)


def _exact_chat(body, claim, model, keep_alive):
    if _digest(body) != claim['body_sha256']:
        return False
    try:
        value = _json(body)
        (message,) = value['messages']
        images = message['images']
        if type(images) is not list or len(images) != 2:
            return False
        expected = {'model': model, 'stream': False, 'format': 'json', 'keep_alive': keep_alive,
                    'options': {'temperature': 0, 'num_ctx': 4096, 'num_predict': 256},
                    'messages': [{'role': 'user', 'content': PROMPT, 'images': images}]}
        return body == _canonical(expected) and [_png_digest(image) for image in images] == [
            claim[key] for key in _IMAGE_DIGESTS]
    except (_BoundaryError, KeyError, TypeError, ValueError):
        return False


def _finished(raw, model):
    try:
        value = _json(raw)
    except _BoundaryError:
        return False
    return (type(value) is dict and value.get('model') == model
            and (value.get('done') is True or value == {'outcome': 'refused', 'model': model}))


@dataclass(frozen=True)
class _Permit:
    request_id: str
    expires: float
    secret_sha256: str = field(repr=False)


class _Run:
    def __init__(self, upstream, pins, claims, keep_alive, deadline, chat_seconds, permit_seconds):
        self.upstream, self.pins = upstream, pins
        self.model, self.keep_alive = pins['model']['name'], keep_alive
        self.claims = {claim['request_id']: claim for claim in claims}
        self.deadline, self.chat_seconds, self.permit_seconds = deadline, chat_seconds, permit_seconds
        self.lock = threading.Lock()
        self.permit, self.active, self.unknown, self.closing = None, False, False, False
        self.started, self.completed = set(), 0

    def snapshot(self):
        with self.lock:
            return {'active': self.active, 'unknown': self.unknown, 'started': len(self.started),
                    'completed': self.completed, 'allowlisted': len(self.claims)}

    def admit(self, binding):
        reply = {'version': 1, 'binding': binding, 'started': False}
        request_id = binding['request_id']
        with self.lock:
            claim = self.claims.get(request_id)
            now = time.monotonic()
            if (claim is None or any(claim[key] != binding[key] for key in _BINDING_KEYS - {'lease_token'})
                    or self.closing or self.unknown or request_id in self.started
                    or now + self.permit_seconds >= self.deadline):
                return reply | {'decision': 'held', 'retry_after_seconds': 30}
            if self.active or self.permit is not None and now < self.permit.expires:
                return reply | {'decision': 'busy', 'retry_after_seconds': 30}
            secret = secrets.token_urlsafe(32)
            self.permit = _Permit(request_id, now + self.permit_seconds, _digest(secret.encode('ascii')))
            return reply | {'decision': 'admitted', 'permit': secret, 'expires_in_seconds': self.permit_seconds}

    def consume(self, secret, request_id, body):
        with self.lock:
            permit = self.permit
            if (permit is None or self.closing or self.unknown or self.active or permit.request_id != request_id
                    or time.monotonic() >= permit.expires
                    or not secrets.compare_digest(permit.secret_sha256, _digest(secret.encode('ascii')))):
                raise _ClientError(403)
            if not _exact_chat(body, self.claims[request_id], self.model, self.keep_alive):
                raise _ClientError(403)
            if time.monotonic() >= permit.expires:
                raise _ClientError(403)
            self.permit, self.active = None, True
            self.started.add(request_id)

    def chat(self, body):
        deadline = min(self.deadline, time.monotonic() + self.chat_seconds)
        finished = False
        try:
            # A changed version or tag fails closed even if the caller skipped the handshake.
            _check_runtime(self.upstream, self.pins, deadline)
            raw = _request(self.upstream, '/api/chat', body, deadline, MAX_RESPONSE)
            finished = _finished(raw, self.model)
            return raw
        finally:
            # The caller's socket is independent of the upstream request. An ambiguous
            # result fences the whole run because closing a transport cannot stop Ollama.
            with self.lock:
                self.active = False
                self.unknown = not finished
                self.completed += int(finished)


class _ClientError(Exception):
    def __init__(self, status):
        self.status = status


class _Headers:
    def __init__(self, stream):
        self.stream, self.remaining = stream, 8192

    def readline(self, limit=-1):
        maximum = self.remaining + 1
        line = self.stream.readline(maximum if limit < 0 else min(limit, maximum))
        self.remaining -= len(line)
        if self.remaining < 0:
            raise _ClientError(431)
        if not line.endswith(b'\r\n') or line.startswith((b' ', b'\t')):
            raise _ClientError(400)
        return line


def _disconnect(connection):
    try:
        connection.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class _Handler(BaseHTTPRequestHandler):
    def handle(self):
        run = self.server.run
        now = time.monotonic()
        self.ingress_deadline = min(now + _INGRESS_SECONDS, run.deadline)
        remaining = max(0, self.ingress_deadline - now)
        self.ingress = threading.Timer(remaining, _disconnect, args=(self.connection,))
        self.ingress.daemon = True
        self.ingress.start()
        try:
            super().handle()
        except _ClientError as error:
            self.send_error(error.status)
        except OSError:
            pass
        finally:
            self.ingress.cancel()

    def parse_request(self):
        stream, self.rfile = self.rfile, _Headers(self.rfile)
        try:
            valid = super().parse_request()
        finally:
            self.rfile = stream
        if valid and (not self.raw_requestline.endswith(b'\r\n') or len(self.requestline.split()) != 3
                      or self.requestline.split()[1] != self.path
                      or self.headers.defects):
            raise _ClientError(400)
        return valid

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self._reply(code, b'{"error":"qualification_gateway"}')

    def _reply(self, code, raw):
        self.close_connection = True
        self.connection.settimeout(max(.001, min(2, self.server.run.deadline - time.monotonic())))
        try:
            self.send_response_only(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(raw)
        except OSError:
            pass

    def _length(self, maximum=None):
        if any(self.headers.get_all(key) for key in ('Transfer-Encoding', 'Content-Encoding', 'Expect')):
            raise _ClientError(400)
        lengths = self.headers.get_all('Content-Length', [])
        if maximum is None and lengths in ([], ['0']):
            return 0
        if len(lengths) != 1 or not re.fullmatch(r'[1-9][0-9]{0,6}', lengths[0]) or maximum is None:
            raise _ClientError(400)
        length = int(lengths[0])
        if length > maximum:
            raise _ClientError(413)
        if self.headers.get_all('Content-Type') != ['application/json']:
            raise _ClientError(415)
        return length

    def _body(self, maximum):
        length = self._length(maximum)
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise _ClientError(400)
        self._end_ingress()
        return raw

    def _end_ingress(self):
        self.ingress.cancel()
        if time.monotonic() >= self.ingress_deadline:
            raise _ClientError(408)

    def _header(self, name, pattern):
        values = self.headers.get_all(name, [])
        if len(values) != 1 or not _matches(pattern, values[0]):
            raise _ClientError(403)
        return values[0]

    def do_GET(self):
        if self.path not in _METADATA_LIMITS:
            raise _ClientError(404)
        self._length()
        self._end_ingress()
        run = self.server.run
        try:
            raw = _request(run.upstream, self.path, None, min(run.deadline, time.monotonic() + 5),
                           _METADATA_LIMITS[self.path])
        except _BoundaryError:
            return self.send_error(502)
        self._reply(200, raw)

    def do_POST(self):
        run = self.server.run
        if self.path == _ADMISSION:
            try:
                binding = _admission_binding(_json(self._body(4096)))
            except _BoundaryError:
                raise _ClientError(400) from None
            return self._reply(200, _canonical(run.admit(binding)))
        if self.path != _CHAT:
            raise _ClientError(404)
        secret = self._header('X-Dentro-Permit', _TOKEN)
        request_id = self._header('X-Dentro-Request-Id', _SHA)
        body = self._body(_MAX_BODY)
        run.consume(secret, request_id, body)
        try:
            raw = run.chat(body)
        except _BoundaryError:
            return self.send_error(502)
        self._reply(200, raw)


class _Server(ThreadingHTTPServer):
    daemon_threads = False
    allow_reuse_address = False
    allow_reuse_port = False

    def __init__(self, address, run):
        self.run = run
        self.address_family = socket.AF_INET6 if ':' in address[0] else socket.AF_INET
        self.slots = threading.BoundedSemaphore(_MAX_CLIENTS)
        self.connections = 0
        super().__init__(address, _Handler)
        host = f'[{address[0]}]' if self.address_family == socket.AF_INET6 else address[0]
        self.url = f'http://{host}:{self.server_port}'

    def server_bind(self):
        # HTTPServer would resolve the private bind address through reverse DNS.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def snapshot(self):
        """Return bounded dispatch counts and ambiguity state without request details."""
        return self.run.snapshot()

    def verify_request(self, request, client_address):
        if time.monotonic() >= self.run.deadline or self.connections >= _MAX_CONNECTIONS:
            return False
        self.connections += 1
        return True

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Request parsing and transport failures must never print input or headers.
        pass


def _bound_address(bind, upstream):
    if (type(bind) not in (tuple, list) or len(bind) != 2 or type(bind[0]) is not str
            or '%' in bind[0] or type(bind[1]) is not int or not 0 <= bind[1] <= 65535):
        raise ValueError('Private literal-IP qualification bind and port required')
    address = ipaddress.ip_address(bind[0])
    if not _private(address) or not _private(ipaddress.ip_address(upstream[1])) or upstream[2] == 0:
        raise ValueError('Qualification requires private literal-IP listen and upstream addresses')
    if (str(address), bind[1]) == upstream[1:]:
        raise ValueError('Qualification listener and Ollama upstream must differ')
    return str(address), bind[1]


@contextmanager
def qualification_gateway(bind, upstream, pins, claims, *, keep_alive_seconds=0, wall_seconds=300,
                          chat_seconds=90, permit_seconds=15):
    """Run a bounded gateway whose launcher holds GPU ownership through upstream teardown.

    Joining the local request threads leaves remote inference possible after a
    transport failure. The launcher owns the isolated runtime and its teardown.
    """
    upstream, pins = _endpoint(upstream), _pins(pins)
    bind = _bound_address(bind, upstream)
    if (type(claims) not in (list, tuple) or not 1 <= len(claims) <= 8
            or type(keep_alive_seconds) is not int or not 0 <= keep_alive_seconds <= 60
            or type(permit_seconds) is not int or not 1 <= permit_seconds <= 30
            or any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0
                   for value in (wall_seconds, chat_seconds))
            or not permit_seconds < wall_seconds <= 900 or not chat_seconds <= min(wall_seconds, 90)):
        raise ValueError('Bounded qualification crop count, retention and deadlines required')
    claims = [_claim(claim) for claim in claims]
    if any(len({claim[key] for claim in claims}) != len(claims) for key in ('physical_key', 'request_id', 'intent_id')):
        raise ValueError('Each qualification crop and request must be unique')
    deadline = time.monotonic() + wall_seconds
    try:
        _check_runtime(upstream, pins, min(deadline, time.monotonic() + 15))
    except _BoundaryError:
        raise NativeExtractionError('Isolated Ollama runtime or model pin check failed') from None
    run = _Run(upstream, pins, claims, keep_alive_seconds, deadline, chat_seconds, permit_seconds)
    with _Server(bind, run) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            with run.lock:
                run.closing = True
                run.permit = None
            server.shutdown()
            thread.join()
