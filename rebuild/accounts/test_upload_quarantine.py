"""Exercise isolated upload quarantine with real PostgreSQL, S3 and streamed input."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import secrets
import socket
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
import time
import unittest
import uuid
from xml.etree import ElementTree

from pypdf import PdfWriter
from rebuild.delivery.contract import canonical

from rebuild.storage import verify as s3
from rebuild.accounts import private_authority as authority, store, upload_capability as upload
from rebuild.accounts import upload_quarantine as quarantine
from rebuild.accounts.test_upload_capability import connect, serve
from rebuild.accounts.work_quota import Limits, Work, reserve

DSN = ('host=dentro-rebuild-b11-f4220261117-vps-db-1 port=5432 '
       'dbname=dentro_vps user=dentro_vps_app')
LIMITS = Limits(30, 200_000, 80, 60)
A_BUCKET, B_BUCKET = sorted(quarantine.BUCKETS)


def _pdf(title):
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.add_metadata({'/Title': title})
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()


@contextmanager
def _s3_proxy(*, truncate=False, after_put=None):
    events = []

    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _request(self, upstream):
            upstream.putrequest(self.command, self.path, skip_host=True, skip_accept_encoding=True)
            for name, value in self.headers.items():
                upstream.putheader(name, value)
            upstream.endheaders()

        def do_PUT(self):
            with suppress(OSError):
                upstream = HTTPConnection(s3.HOST, timeout=3)
                try:
                    self._request(upstream)
                    length = 31 if truncate else int(self.headers['Content-Length'])
                    upstream.send(self.rfile.read(length))
                    if truncate:
                        upstream.sock.shutdown(socket.SHUT_WR)
                    with upstream.getresponse() as response:
                        events.append(('PUT', response.status))
                    if after_put is not None:
                        after_put()
                    self.connection.shutdown(socket.SHUT_RDWR)
                finally:
                    upstream.close()

        def do_GET(self):
            upstream = HTTPConnection(s3.HOST, timeout=3)
            try:
                self._request(upstream)
                with upstream.getresponse() as response:
                    events.append(('GET', response.status))
                    raw = response.read(4096)
                    self.send_response(response.status)
                    for name in ('Content-Length', 'Content-Type', 'X-Amz-Request-Id'):
                        for value in response.headers.get_all(name, []):
                            self.send_header(name, value)
                    self.end_headers()
                    self.wfile.write(raw)
            finally:
                upstream.close()

    with ThreadingHTTPServer(('127.0.0.1', 0), Proxy) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        try:
            yield server.server_port, events
        finally:
            server.shutdown()
            thread.join(1)


class UploadQuarantineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('DATABASE_DSN') != DSN:
            raise RuntimeError('F4.2 requires its isolated PostgreSQL database')
        cls.s3_ip = socket.gethostbyname('s3')
        if IPv4Address(cls.s3_ip) not in IPv4Network('10.233.192.32/28'):
            raise RuntimeError('F4.2 requires its isolated S3 client network')
        with connect() as connection:
            version = connection.execute('SHOW server_version_num').fetchone()[0]
            if not 160000 <= int(version) < 170000:
                raise RuntimeError('F4.2 requires PostgreSQL 16')
        cls.credentials = [json.loads((Path('/run/f42-identities') / f'{owner}.json').read_bytes())
                           for owner in ('owner-a', 'owner-b')]
        cls.accounts = [cls._account() for _ in cls.credentials]

    @staticmethod
    def _account():
        login, password = 'f42_' + uuid.uuid4().hex[:20], secrets.token_urlsafe(24)
        with connect() as connection:
            owner = store.create_account(connection, login, password, 'Quarantine fixture')
        token, csrf, _ = store.login_password(connect, login, password, None)
        return owner, token, csrf

    def setUp(self):
        authority_key, fixture_key, service_key = ((1, secrets.token_bytes(32)) for _ in range(3))
        self.origin, self.fixture, self.service = lambda: authority_key, lambda: fixture_key, lambda: service_key
        self.checked = Event()
        self.vps = self.enterContext(serve(self._vps))
        self.spool = Path(self.enterContext(TemporaryDirectory(prefix='f42-fixture-spool-')))
        self.scopes = {str(account[0]): (bucket, key) for account, bucket, key in
                       zip(self.accounts, (A_BUCKET, B_BUCKET), self.credentials)}
        self.gateway = self._gateway()
        self.body = _pdf('quarantine fixture A')
        self.other_body = _pdf('quarantine fixture B')

    def _gateway(self, port=None, *, vps_port=None):
        return quarantine.FixtureQuarantine(self.scopes, self.spool, self.s3_ip if port is None else '127.0.0.1',
                                             self.vps.server_port if vps_port is None else vps_port,
                                             self.fixture, self.service, s3_port=8333 if port is None else port)

    def _vps(self, method, target, raw):
        receipt = upload.vps_preflight(method, target, raw, connect, self.origin, self.service)
        self.checked.set()
        return receipt

    def _issue(self, owner=0, *, object_id=None, cap=2048):
        account = self.accounts[owner]
        if object_id is None:
            object_id = 'fixture-' + uuid.uuid4().hex
        with connect() as connection:
            hold = reserve(connection, *account[1:], uuid.uuid4(), Work('upload', object_id, 1, cap), LIMITS)
        signed = upload.issue_upload(connect, *account[1:], hold.handle, uuid.uuid4(), self.origin)
        return signed

    def _upload(self, cap, body, *, declared=None, content_type='application/pdf', gateway=None):
        if gateway is None:
            gateway = self.gateway
        writer, reader = socket.socketpair()
        with writer, reader:
            writer.sendall(body)
            writer.shutdown(socket.SHUT_WR)
            return gateway.accept(canonical(cap), content_type, len(body) if declared is None else declared, reader)

    def _stage_path(self, cap, gateway=None):
        if gateway is None:
            gateway = self.gateway
        claims = cap['claims']
        ref = tuple(claims[key] for key in ('owner_id', 'object_id', 'generation', 'authorization_revision'))
        bucket, key = self.scopes[claims['owner_id']][0], gateway._stages[ref].key
        self.assertRegex(key, r'^f42-quarantine/[a-f0-9]{32}$')
        return f'/{bucket}/{key}'

    def _assert_pending(self, cap):
        claims = cap['claims']
        with connect() as connection:
            row = connection.execute('''SELECT p.ready_message_id,p.content_digest,p.byte_count,q.state
                FROM dentro_app_private_object p JOIN dentro_app_work_reservation q
                  ON (q.owner_id,q.dispatch_id)=(p.owner_id,p.command_id)
                WHERE p.owner_id=%s AND p.object_id=%s AND p.generation=%s''',
                (claims['owner_id'], claims['object_id'], claims['generation'])).fetchone()
        self.assertEqual(row, (None, None, None, 'dispatched'))

    def _revoke(self, cap):
        claims = cap['claims']
        with connect() as connection:
            authority.revoke_authorization(connection, uuid.UUID(claims['owner_id']), claims['authorization_revision'])

    def test_two_owners_get_opaque_immutable_quarantine_in_separate_private_buckets(self):
        object_id = 'identical.settings:' + uuid.uuid4().hex
        first, second = (self._issue(i, object_id=object_id) for i in (0, 1))
        paths = []
        for i, cap in enumerate((first, second)):
            expected = {'state': 'quarantined', 'byte_count': len(self.body)}
            self.assertEqual(self._upload(cap, self.body), expected)
            self.assertEqual(self._upload(cap, self.body), expected)
            path = self._stage_path(cap)
            self.assertNotIn(object_id, path)
            paths.append(path)
            self.assertEqual(s3.request('PUT', path, self.credentials[i], self.other_body,
                                        extra={'if-none-match': '*'})[0], 412)
            status, body, _ = s3.request('GET', path, self.credentials[i])
            self.assertEqual((status, body), (200, self.body))
            self.assertEqual(s3.request('GET', path, self.credentials[1 - i])[0], 403)
            self.assertEqual(s3.request('GET', path)[0], 403)
            listed, xml, _ = s3.request('GET', '/', self.credentials[i])
            self.assertEqual(listed, 200)
            self.assertEqual({node.text for node in ElementTree.fromstring(xml).findall('.//{*}Bucket/{*}Name')},
                             {self.scopes[cap['claims']['owner_id']][0]})
            self._assert_pending(cap)
        self.assertNotEqual(paths[0].rsplit('/', 1)[1], paths[1].rsplit('/', 1)[1])
        self.assertEqual(list(self.spool.iterdir()), [])

    def test_complete_pdf_spans_multiple_chunks_at_its_exact_signed_cap(self):
        body = _pdf('x' * (2 * quarantine.CHUNK_BYTES + 64))
        cap = self._issue(owner=1, cap=len(body))
        writer, reader = socket.socketpair()

        def stream():
            writer.sendall(body)
            writer.shutdown(socket.SHUT_WR)

        with writer, reader, ThreadPoolExecutor(max_workers=1) as pool:
            sending = pool.submit(stream)
            self.assertEqual(self.gateway.accept(canonical(cap), 'application/pdf', len(body), reader),
                             {'state': 'quarantined', 'byte_count': len(body)})
            sending.result(timeout=2)
        path = self._stage_path(cap)
        stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
        headers = s3.signature('GET', path, '', b'', self.credentials[1], stamp)
        connection = HTTPConnection(s3.HOST, timeout=3)
        try:
            connection.request('GET', path, headers=headers)
            with connection.getresponse() as response:
                self.assertEqual((response.status, response.getheader('Content-Length')), (200, str(len(body))))
                self.assertEqual(sha256(response.read(len(body) + 1)).digest(), sha256(body).digest())
        finally:
            connection.close()
        self._assert_pending(cap)

    def test_rejects_short_overlong_oversized_and_malformed_pdf_without_allocating_stage(self):
        cap = self._issue(cap=len(self.body))
        for body, declared, mime in ((self.body[:-1], len(self.body), 'application/pdf'),
                                     (self.body + b'x', len(self.body), 'application/pdf'),
                                     (self.body, len(self.body) + 1, 'application/pdf'),
                                     (self.body, len(self.body), 'text/plain'),
                                     (b'%PDF-1.7\n%%EOF\n', None, 'application/pdf'),
                                     (self.body[:-6], None, 'application/pdf')):
            with self.subTest(declared=declared, size=len(body), mime=mime), self.assertRaises(ValueError):
                self._upload(cap, body, declared=declared, content_type=mime)
        self.assertEqual((self.gateway._stages, list(self.spool.iterdir())), ({}, []))
        self._assert_pending(cap)

    def test_input_stream_trickle_expires_without_a_stage(self):
        cap = self._issue()
        writer, reader = socket.socketpair()
        with writer, reader, ThreadPoolExecutor(max_workers=1) as pool:
            start = time.monotonic()
            future = pool.submit(self.gateway.accept, canonical(cap), 'application/pdf', len(self.body), reader, timeout=2)
            self.assertTrue(self.checked.wait(1.8))
            for byte in self.body[:6]:
                writer.sendall(bytes((byte,)))
                time.sleep(0.15)
            with self.assertRaises(TimeoutError):
                future.result(timeout=2)
            self.assertLess(time.monotonic() - start, 2.7)
        self.assertEqual((self.gateway._stages, list(self.spool.iterdir())), ({}, []))

    def test_shared_deadline_stops_a_trickled_f41_receipt_before_the_body(self):
        cap = self._issue()
        with serve(self._vps, chunk_delay=0.02) as slow_vps:
            gate = self._gateway(vps_port=slow_vps.server_port)
            writer, reader = socket.socketpair()
            with writer, reader:
                start = time.monotonic()
                with self.assertRaises(upload.AuthorityUnavailable):
                    gate.accept(canonical(cap), 'application/pdf', len(self.body), reader, timeout=1.1)
                self.assertTrue(self.checked.is_set())
                self.assertLess(time.monotonic() - start, 1.9)
            self.assertEqual((gate._stages, list(self.spool.iterdir())), ({}, []))

    def test_refuses_revocation_between_initial_authentication_and_spooling(self):
        cap = self._issue()
        writer, reader = socket.socketpair()
        with writer, reader, ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.gateway.accept, canonical(cap), 'application/pdf', len(self.body), reader)
            self.assertTrue(self.checked.wait(3))
            self._revoke(cap)
            writer.sendall(self.body)
            writer.shutdown(socket.SHUT_WR)
            with self.assertRaises(store.Denied):
                future.result(timeout=7)
        self.assertEqual((self.gateway._stages, list(self.spool.iterdir())), ({}, []))
        self._assert_pending(cap)

    def test_rechecks_vps_when_unavailable_or_supplied_capability_was_altered(self):
        cap = self._issue()
        with socket.socket() as closed:
            closed.bind(('127.0.0.1', 0))
            gate = self._gateway(vps_port=closed.getsockname()[1])
            with self.assertRaises(upload.AuthorityUnavailable):
                self._upload(cap, self.body, gateway=gate)
        altered = {**cap, 'claims': {**cap['claims'], 'max_bytes': 3000}}
        with self.assertRaises(store.Denied):
            self._upload(altered, self.body)
        self.assertEqual((self.gateway._stages, list(self.spool.iterdir())), ({}, []))

    def test_after_s3_dropped_success_response_exact_bytes_reverify_without_second_put(self):
        cap = self._issue()
        with _s3_proxy() as (port, events):
            gate = self._gateway(port)
            with self.subTest(s3_events=events):
                self.assertEqual(self._upload(cap, self.body, gateway=gate)['state'], 'quarantined')
                self.assertEqual(events, [('PUT', 200), ('GET', 200)])
            self.assertEqual(self._upload(cap, self.body, gateway=gate)['state'], 'quarantined')
            self.assertEqual(events, [('PUT', 200), ('GET', 200), ('GET', 200)])
            with self.assertRaises(quarantine.StageConflict):
                self._upload(cap, self.other_body, gateway=gate)
            self.assertEqual(len(events), 3)
        path = self._stage_path(cap, gate)
        self.assertEqual(s3.request('GET', path, self.credentials[0])[:2], (200, self.body))
        self._assert_pending(cap)

    def test_s3_connection_crash_with_partial_put_never_verifies_a_quarantine(self):
        cap = self._issue()
        with _s3_proxy(truncate=True) as (port, events):
            gate = self._gateway(port)
            for body in (self.body, self.body):
                with self.assertRaises(quarantine.QuarantineError):
                    self._upload(cap, body, gateway=gate)
            with self.assertRaises(quarantine.StageConflict):
                self._upload(cap, self.other_body, gateway=gate)
            self.assertEqual(events, [('PUT', 499), ('GET', 404), ('GET', 404)])
        self.assertEqual(s3.request('GET', self._stage_path(cap, gate), self.credentials[0])[0], 404)
        self._assert_pending(cap)

    def test_revocation_during_put_keeps_bytes_quarantine_only_and_denies_success(self):
        cap = self._issue()
        with _s3_proxy(after_put=lambda: self._revoke(cap)) as (port, events):
            gate = self._gateway(port)
            with self.assertRaises(store.Denied):
                self._upload(cap, self.body, gateway=gate)
            self.assertEqual(events, [('PUT', 200), ('GET', 200)])
            with self.assertRaises(store.Denied):
                self._upload(cap, self.body, gateway=gate)
            self.assertEqual(len(events), 2)
        self.assertEqual(s3.request('GET', self._stage_path(cap, gate), self.credentials[0])[:2], (200, self.body))
        self._assert_pending(cap)

    def test_corrupted_same_length_storage_bytes_are_not_accepted_or_rewritten(self):
        cap = self._issue()
        self._upload(cap, self.body)
        path = self._stage_path(cap)
        corrupt = b'X' + self.body[1:]
        self.assertEqual(s3.request('PUT', path, self.credentials[0], corrupt)[0], 200)
        with self.assertRaises(quarantine.QuarantineError):
            self._upload(cap, self.body)
        self.assertEqual(s3.request('GET', path, self.credentials[0])[:2], (200, corrupt))
        self._assert_pending(cap)

    def test_concurrent_different_bytes_for_one_intent_allow_one_immutable_write(self):
        cap = self._issue()
        barrier = Barrier(2)

        def submit(body):
            barrier.wait(3)
            try:
                return self._upload(cap, body)['state']
            except quarantine.StageConflict:
                return 'conflict'

        with ThreadPoolExecutor(max_workers=2) as pool:
            bodies = (self.body, self.other_body)
            outcomes = list(pool.map(submit, bodies))
        self.assertCountEqual(outcomes, ['quarantined', 'conflict'])
        actual = s3.request('GET', self._stage_path(cap), self.credentials[0])[:2]
        self.assertEqual(actual, (200, bodies[outcomes.index('quarantined')]))
        self._assert_pending(cap)


if __name__ == '__main__':
    unittest.main()
