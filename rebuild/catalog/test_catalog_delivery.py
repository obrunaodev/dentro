"""Exercise catalog sender authentication and response failures over isolated HTTP."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import uuid4

from rebuild.catalog.auth import OFFICIAL_PATH, PATH, headers, verify
from rebuild.catalog.official_wire import AREA_FREE_VERSION
from rebuild.catalog.publisher import attempt_catalog_delivery
from rebuild.delivery.contract import MAX_WIRE_BYTES, ContractError, canonical, digest

from rebuild.catalog.test_official_wire import _authority_hold, _reference


_ENDPOINT = 'http://api:8000'
_V1_PAYLOAD = json.loads(Path(__file__).with_name('synthetic.json').read_bytes())['payload']


def _message(version):
    payload = _V1_PAYLOAD if version == '1.0.0' else _reference()
    if version == '2.1.0':
        payload = _authority_hold(payload)
    if version == AREA_FREE_VERSION:
        payload['offering']['area'] = None
    return {'schema_version': version, 'message_id': str(uuid4()), 'kind': 'catalog_revision',
            'subject': 'iaia-transfer', 'audience': 'vps-transfer', 'stream': 'iaia-events',
            'sequence': 1, 'payload_digest': digest(payload), 'payload': payload}


def _receipt(message):
    return {'schema_version': message['schema_version'], 'receipt_id': str(uuid4()),
            'message_id': message['message_id'], 'receiver': message['audience'],
            'stream': message['stream'], 'sequence': message['sequence'],
            'envelope_digest': digest(message), 'durable_commit_id': str(uuid4()), 'disposition': 'applied'}


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        raw = self.rfile.read(int(self.headers['Content-Length']))
        supplied = {key.lower(): value for key, value in self.headers.items()}
        self.server.requests.append((self.path, raw, supplied))
        self.server.reply(self)

    def log_message(self, *_arguments):
        pass


class CatalogDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            addresses = {result[4][0] for result in socket.getaddrinfo('api', 8000, type=socket.SOCK_STREAM)}
        except socket.gaierror:
            addresses = set()
        if addresses != {'127.0.0.1'}:
            raise unittest.SkipTest('Use an isolated loopback alias for api:8000')

    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        token = directory / 'transfer.json'
        token.touch(mode=0o600)
        token.write_text(json.dumps({'epoch': 2, 'key': secrets.token_hex(32)}))
        self.enterContext(patch.dict(os.environ, {'TRANSFER_TOKEN_FILE': str(token),
                                                 'http_proxy': 'http://127.0.0.1:1', 'no_proxy': ''}))
        self.server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 8000), _Handler))
        self.server.requests = []
        self.release = Event()
        self.worker = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        self.worker.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.release.set()
        self.server.shutdown()
        self.worker.join(timeout=2)

    def _reply(self, raw, signed, *, declared_length=None, stalled=False):
        def send(handler):
            handler.send_response(200)
            for key, value in signed.items():
                handler.send_header(key, value)
            handler.send_header('Content-Length', str(len(raw) if declared_length is None else declared_length))
            handler.end_headers()
            if stalled:
                self.release.wait(timeout=12)
            else:
                handler.wfile.write(raw)
        self.server.reply = send

    def _sign_ack(self, path, message, ack):
        raw = canonical(ack)
        return raw, headers(raw, 'ack', path=path, original=message)

    def test_supported_versions_use_exact_paths_bytes_and_authenticated_receipts(self):
        for version, path in (('1.0.0', PATH), ('2.0.0', OFFICIAL_PATH), ('2.1.0', OFFICIAL_PATH),
                              (AREA_FREE_VERSION, OFFICIAL_PATH)):
            with self.subTest(version=version):
                message = _message(version)
                receipt = _receipt(message)
                self._reply(*self._sign_ack(path, message, receipt))
                self.assertEqual(attempt_catalog_delivery(message, _ENDPOINT), receipt)
                actual_path, raw, supplied = self.server.requests[-1]
                self.assertEqual((actual_path, raw), (path, canonical(message)))
                verify(raw, supplied, 'deliver', message, path=path)

    def test_authenticated_wrong_identity_and_version_never_return_a_receipt(self):
        for version, path, other_version in (('1.0.0', PATH, '2.0.0'), ('2.0.0', OFFICIAL_PATH, '2.1.0'),
                                             ('2.1.0', OFFICIAL_PATH, '2.0.0'),
                                             (AREA_FREE_VERSION, OFFICIAL_PATH, '2.0.0')):
            message = _message(version)
            receipt = _receipt(message)
            for field, wrong in (('message_id', str(uuid4())), ('schema_version', other_version)):
                with self.subTest(version=version, field=field):
                    self._reply(*self._sign_ack(path, message, {**receipt, field: wrong}))
                    with self.assertRaises(ContractError):
                        attempt_catalog_delivery(message, _ENDPOINT)

    def test_response_status_can_be_lost_and_the_same_envelope_retried(self):
        message = _message('2.1.0')
        receipt = _receipt(message)
        self._reply(*self._sign_ack(OFFICIAL_PATH, message, receipt))
        with self.assertRaisesRegex(ConnectionError, 'Injected lost response after receiver HTTP status'):
            attempt_catalog_delivery(message, _ENDPOINT, lose_response=True)
        self.assertEqual(attempt_catalog_delivery(message, _ENDPOINT), receipt)
        self.assertEqual([request[:2] for request in self.server.requests], [(OFFICIAL_PATH, canonical(message))] * 2)

    def test_truncated_framing_and_oversize_bodies_are_rejected(self):
        message = _message('2.0.0')
        raw, signed = self._sign_ack(OFFICIAL_PATH, message, _receipt(message))
        self._reply(raw, signed, declared_length=len(raw) + 1)
        with self.assertRaisesRegex(ConnectionError, 'Incomplete transfer response body'):
            attempt_catalog_delivery(message, _ENDPOINT)
        self._reply(b' ' * (MAX_WIRE_BYTES + 1), signed)
        with self.assertRaisesRegex(ContractError, 'Transfer ACK is too large'):
            attempt_catalog_delivery(message, _ENDPOINT)

    def test_stalled_body_hits_the_http_socket_timeout(self):
        message = _message('2.0.0')
        self._reply(*self._sign_ack(OFFICIAL_PATH, message, _receipt(message)), stalled=True)
        with self.assertRaises(TimeoutError):
            attempt_catalog_delivery(message, _ENDPOINT)
        self.assertEqual([request[0] for request in self.server.requests], [OFFICIAL_PATH])

    def test_redirect_never_reaches_a_second_path(self):
        def redirect(handler):
            handler.send_response(307)
            handler.send_header('Location', _ENDPOINT + '/redirect-target')
            handler.send_header('Content-Length', '0')
            handler.end_headers()

        self.server.reply = redirect
        with self.assertRaises(HTTPError) as error:
            attempt_catalog_delivery(_message('1.0.0'), _ENDPOINT)
        with error.exception as redirect_response:
            self.assertEqual(redirect_response.code, 307)
        self.assertEqual([request[0] for request in self.server.requests], [PATH])

    def test_invalid_endpoint_and_future_version_never_reach_http(self):
        message = _message('2.1.0')
        with self.assertRaisesRegex(ValueError, 'Unrecognized transfer endpoint'):
            attempt_catalog_delivery(message, _ENDPOINT + '/')
        with self.assertRaisesRegex(ContractError, 'Unsupported catalog delivery version'):
            attempt_catalog_delivery({**message, 'schema_version': '2.4.0'}, _ENDPOINT)
        self.assertEqual(self.server.requests, [])
