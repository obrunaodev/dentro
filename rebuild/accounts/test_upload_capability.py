"""Verify the isolated F4.1 protocol over real loopback HTTP and PostgreSQL 16."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import secrets
from socket import SHUT_RDWR
from threading import Thread
import time
import unittest
import uuid

from rebuild.catalog.database import connect as connect_side
from rebuild.delivery.contract import ContractError, canonical, load_wire

from rebuild.accounts import private_authority as authority, store, upload_capability as upload
from rebuild.accounts.security import token_digest
from rebuild.accounts.work_quota import Limits, Work, reserve

DSN = ('host=dentro-rebuild-b11-f4120261117-vps-db-1 port=5432 '
       'dbname=dentro_vps user=dentro_vps_app')
LIMITS = Limits(3, 1024, 10, 60)


def connect():
    return connect_side('vps')


@contextmanager
def serve(handler, *, chunk_delay=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.do_POST()

        def do_POST(self):
            try:
                self.connection.settimeout(3)
                lengths = self.headers.get_all('Content-Length', [])
                if (self.headers.get_all('Content-Type', []) != ['application/json']
                        or self.headers.defects or 'Transfer-Encoding' in self.headers
                        or 'Content-Encoding' in self.headers or len(lengths) != 1
                        or not lengths[0].isascii() or not lengths[0].isdecimal()
                        or len(lengths[0]) > 4 or not 1 <= int(lengths[0]) <= upload.MAX_BODY):
                    raise ContractError('Invalid fixture framing')
                raw = self.rfile.read(int(lengths[0]))
                if len(raw) != int(lengths[0]):
                    raise ContractError('Incomplete fixture framing')
                # The base handler normalizes leading double slashes in self.path.
                body = handler(self.command, self.requestline.split()[1], raw)
                if body is None:
                    self.connection.shutdown(SHUT_RDWR)
                    return
                code = 200
            except (ContractError, OSError):
                code, body = 400, b''
            except store.Denied:
                code, body = 403, b''
            except upload.AuthorityUnavailable:
                code, body = 503, b''
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            with suppress(OSError):
                if chunk_delay:
                    for byte in body:
                        self.wfile.write(bytes((byte,)))
                        time.sleep(chunk_delay)
                else:
                    self.wfile.write(body)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(1)


def call(port, target, raw, method='POST'):
    client = HTTPConnection('127.0.0.1', port, timeout=4)
    try:
        client.request(method, target, raw, {'Content-Type': 'application/json'})
        with client.getresponse() as response:
            return response.status, response.read()
    finally:
        client.close()


class UploadCapabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('DATABASE_DSN') != DSN:
            raise RuntimeError('F4.1 requires the isolated PostgreSQL candidate')
        with connect() as connection:
            version = connection.execute('SHOW server_version_num').fetchone()[0]
            if not 160000 <= int(version) < 170000:
                raise RuntimeError('F4.1 requires PostgreSQL 16')

    def setUp(self):
        self.now = 1000
        self.credentials = {name: (1, secrets.token_bytes(32)) for name in ('origin', 'fixture', 'service')}
        self.origin = lambda: self.credentials['origin']
        self.fixture = lambda: self.credentials['fixture']
        self.service = lambda: self.credentials['service']
        self.clock = lambda: self.now
        self.vps = self.enterContext(serve(self._vps))
        self.vps_port = self.vps.server_port
        self.iaia = self.enterContext(serve(self._iaia))

    def _vps(self, method, target, raw):
        return upload.vps_preflight(method, target, raw, connect, self.origin, self.service, clock=self.clock)

    def _iaia(self, method, target, raw):
        return upload.iaia_preflight(method, target, raw, self.vps_port, self.fixture, self.service, clock=self.clock)

    def _account(self):
        login = 'f41_' + uuid.uuid4().hex[:20]
        password = secrets.token_urlsafe(24)
        with connect() as connection:
            owner = store.create_account(connection, login, password, 'Upload preflight fixture')
        token, csrf, _ = store.login_password(connect, login, password, None)
        return owner, token, csrf

    def _reservation(self, account, max_bytes=137):
        with connect() as connection:
            return reserve(connection, *account[1:], uuid.uuid4(), Work('upload', 'same.file', 1, max_bytes), LIMITS)

    def _issue(self, account, reservation, *, command_id=None):
        return upload.issue_upload(connect, *account[1:], reservation.handle,
                                   uuid.uuid4() if command_id is None else command_id, self.origin, clock=self.clock)

    def _request(self, capability, endpoint=upload.IAIA, loader=None):
        if loader is None:
            loader = self.fixture if endpoint == upload.IAIA else self.service
        return upload.make_request(endpoint, capability, loader, clock=self.clock)

    def _submit(self, capability):
        return call(self.iaia.server_port, upload.IAIA[0], self._request(capability))

    def _wait_on_owner(self, blocker):
        with connect() as observer:
            # PostgreSQL otherwise caches the first pg_stat_activity snapshot in this transaction.
            observer.autocommit = True
            deadline = time.monotonic() + 1.4  # Less than the runtime's 2-second PG lock budget.
            while time.monotonic() < deadline:
                if observer.execute('SELECT EXISTS (SELECT 1 FROM pg_stat_activity '
                                    'WHERE %s = ANY(pg_blocking_pids(pid)))', (blocker.info.backend_pid,)).fetchone()[0]:
                    return
                time.sleep(0.01)
        self.fail('The request did not wait on the PostgreSQL owner lock')

    def _while_waiting_for_owner(self, account, action, change):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with connect() as blocker:
                blocker.execute('SELECT owner_id FROM dentro_app_account WHERE owner_id=%s FOR UPDATE', (account[0],))
                future = pool.submit(action)
                self._wait_on_owner(blocker)
                change(blocker)
            return future.result(timeout=4)

    def test_two_authenticated_owners_receive_exact_upload_only_receipts(self):
        first, second = self._account(), self._account()
        first_hold, second_hold = self._reservation(first), self._reservation(second, 271)
        with self.assertRaises(store.Denied):
            self._issue(first, second_hold)
        for account, hold, size in ((first, first_hold, 137), (second, second_hold, 271)):
            with self.subTest(size=size):
                for invalid_csrf in (None, secrets.token_hex(32)):
                    with self.assertRaises(store.Denied):
                        self._issue((*account[:2], invalid_csrf), hold)
                command = uuid.uuid4()
                cap = self._issue(account, hold, command_id=command)
                claims = cap['claims']
                self.assertEqual(set(claims), set(upload.CAPABILITY))
                self.assertEqual((claims['owner_id'], claims['object_id'], claims['generation'],
                                  claims['authorization_revision'], claims['max_bytes'], claims['method']),
                                 (str(account[0]), 'same.file', 1, 1, size, 'upload'))
                self.assertEqual(claims['expires_at'] - claims['issued_at'], 300)
                self.assertNotEqual(self._issue(account, hold, command_id=command), cap)
                with self.assertRaises(store.Conflict):
                    self._issue(account, hold)
                raw = self._request(cap)
                status, body = call(self.iaia.server_port, upload.IAIA[0], raw)
                self.assertEqual(status, 200)
                receipt = upload.verify_receipt(upload.IAIA, raw, body, self.fixture, clock=self.clock)
                self.assertEqual(receipt['decision'], 'upload-preflight')
                self.assertEqual(set(receipt), {'schema_version', 'decision', 'nonce', 'audience',
                                                'request_digest', 'credential_epoch', 'expires_at'})
                self.assertNotIn(str(account[0]).encode(), body)
                self.assertNotIn(cap['signature'].encode(), body)

    def test_rejects_wrong_targets_methods_extra_fields_duplicate_keys_and_digest(self):
        account = self._account()
        cap = self._issue(account, self._reservation(account))
        raw = self._request(cap)
        for suffix in ('/', '?next=finalize', '?'):
            self.assertEqual(call(self.iaia.server_port, upload.IAIA[0] + suffix, raw), (403, b''))
        self.assertEqual(call(self.iaia.server_port, '/' + upload.IAIA[0], raw), (403, b''))
        self.assertEqual(call(self.iaia.server_port, upload.IAIA[0].replace('preflight', '%70reflight'), raw), (403, b''))
        self.assertEqual(call(self.iaia.server_port, upload.IAIA[0], raw, 'GET'), (403, b''))
        self.assertEqual(call(self.iaia.server_port, '/fixture/v1/private-upload/finalize', raw), (403, b''))
        self.assertEqual(call(self.iaia.server_port, '/fixture/v1/private-upload/download', raw), (403, b''))
        request = load_wire(raw)
        malformed = (canonical({**request, 'bucket': 'foreign'}),
                     canonical({**request, 'capability': {**cap, 'signed_url': 'foreign'}}),
                     raw.replace(b'"claims":{', b'"claims":{"method":"download",', 1),
                     raw.replace(b'"binding":{', b'"binding":{"nonce":"foreign",', 1),
                     b' ' + raw, b'x' * (upload.MAX_BODY + 1))
        for bad in malformed:
            with self.subTest(size=len(bad)):
                self.assertEqual(call(self.iaia.server_port, upload.IAIA[0], bad), (400, b''))
        self.assertEqual(call(self.iaia.server_port, upload.IAIA[0], raw.replace(b'same.file', b'new.file')), (403, b''))
        self.assertEqual(call(self.vps.server_port, upload.VPS[0] + '?x=1', self._request(cap, upload.VPS)), (403, b''))

    def test_rejects_modified_scope_cap_and_wrong_credentials(self):
        first, second = self._account(), self._account()
        cap = self._issue(first, self._reservation(first))
        self._issue(second, self._reservation(second))
        for changes in ({'max_bytes': 138}, {'owner_id': str(second[0])},
                        {'generation': 2}, {'authorization_revision': 2}, {'issued_at': self.now - 1}):
            with self.subTest(changes=sorted(changes)):
                altered = {**cap, 'claims': {**cap['claims'], **changes}}
                self.assertEqual(self._submit(altered), (403, b''))
        for original, altered in ((b'iaia-upload-fixture', b'somewhere-else'), (b'upload"', b'finalize"'),
                                  (b'"max_bytes":137', b'"max_bytes":26214401')):
            raw = self._request(cap).replace(original, altered, 1)
            self.assertEqual(call(self.iaia.server_port, upload.IAIA[0], raw), (400, b''))
        binding, assertion = self._request(cap).split(b'"capability":', 1)
        bad_cap_audience = binding + b'"capability":' + assertion.replace(b'iaia-upload-fixture', b'somewhere-else', 1)
        self.assertEqual(call(self.iaia.server_port, upload.IAIA[0], bad_cap_audience), (400, b''))
        wrong_key = lambda: (1, secrets.token_bytes(32))
        self.assertEqual(call(self.iaia.server_port, upload.IAIA[0], self._request(cap, loader=wrong_key)), (403, b''))
        self.assertEqual(call(self.vps.server_port, upload.VPS[0], self._request(cap, upload.VPS, self.fixture)), (403, b''))
        old_service_request = self._request(cap, upload.VPS)
        self.credentials['service'] = (2, secrets.token_bytes(32))
        self.assertEqual(call(self.vps.server_port, upload.VPS[0], old_service_request), (403, b''))
        self.assertEqual(self._submit(cap)[0], 200)

    def test_blocked_lane_and_staged_bytes_deny_upload_preflight(self):
        account = self._account()
        hold = self._reservation(account)
        command = uuid.uuid4()
        cap = self._issue(account, hold, command_id=command)
        with connect() as connection:
            connection.execute("""INSERT INTO dentro_app_transfer_lane(stream,cursor,blocked_through)
                VALUES ('iaia-events',0,1) ON CONFLICT (stream) DO UPDATE
                SET blocked_through=dentro_app_transfer_lane.cursor+1""")
        try:
            self.assertEqual(self._submit(cap), (403, b''))
            with self.assertRaises(store.Denied):
                self._issue(account, hold, command_id=command)
        finally:
            with connect() as connection:
                connection.execute("UPDATE dentro_app_transfer_lane SET blocked_through=cursor WHERE stream='iaia-events'")
        self.assertEqual(self._submit(cap)[0], 200)
        ref = authority.ObjectRef(account[0], 'same.file', 1, 1)
        with connect() as connection:
            authority.record_staged(connection, ref, command, sha256(b'fixture').hexdigest(), 7)
        self.assertEqual(self._submit(cap), (403, b''))

    def test_revocation_wins_on_owner_lock_and_other_owner_still_passes(self):
        first, second = self._account(), self._account()
        cap = self._issue(first, self._reservation(first))
        other = self._issue(second, self._reservation(second))
        self.assertEqual(self._while_waiting_for_owner(first, lambda: self._submit(cap),
                         lambda connection: authority.revoke_authorization(connection, first[0], 1)), (403, b''))
        self.assertEqual(self._submit(other)[0], 200)

    def test_capability_expiry_wins_after_waiting_for_owner_lock(self):
        account = self._account()
        cap = self._issue(account, self._reservation(account))
        self.now = cap['claims']['expires_at'] - 1
        self.assertEqual(self._while_waiting_for_owner(account, lambda: self._submit(cap),
                         lambda _: setattr(self, 'now', self.now + 1)), (403, b''))

    def test_service_request_expiry_wins_after_waiting_for_owner_lock(self):
        account = self._account()
        cap = self._issue(account, self._reservation(account))
        self.assertEqual(self._while_waiting_for_owner(account, lambda: self._submit(cap),
                         lambda _: setattr(self, 'now', self.now + upload.REQUEST_LIFETIME)), (403, b''))
        self.assertEqual(self._submit(cap)[0], 200)

    def test_credential_rotation_wins_after_waiting_for_owner_lock(self):
        account = self._account()
        hold = self._reservation(account)
        command = uuid.uuid4()
        cap = self._issue(account, hold, command_id=command)
        for credential in ('service', 'origin'):
            with self.subTest(credential=credential):
                epoch = self.credentials[credential][0] + 1
                self.assertEqual(self._while_waiting_for_owner(account, lambda: self._submit(cap),
                                 lambda _: self.credentials.update({credential: (epoch, secrets.token_bytes(32))})),
                                 (403, b''))
        self.assertEqual(self._submit(cap), (403, b''))
        self.assertEqual(self._submit(self._issue(account, hold, command_id=command))[0], 200)

    def test_session_rotation_and_expiry_win_after_waiting_for_owner_lock(self):
        account = self._account()
        hold = self._reservation(account)
        rotated = []
        with self.assertRaises(store.Denied):
            self._while_waiting_for_owner(account, lambda: self._issue(account, hold),
                                          lambda connection: rotated.extend(store.rotate(connection, *account[1:])))
        replacement = (account[0], *rotated[:2])
        with self.assertRaises(store.Denied):
            self._while_waiting_for_owner(replacement, lambda: self._issue(replacement, hold),
                lambda connection: connection.execute('UPDATE dentro_app_account_session SET expires_at=clock_timestamp() '
                                                       'WHERE token_digest=%s', (token_digest(replacement[1]),)))

    def test_refuses_vps_outage_and_previous_positive_receipt_with_wrong_nonce(self):
        account = self._account()
        cap = self._issue(account, self._reservation(account))
        request = self._request(cap, upload.VPS)
        status, receipt = call(self.vps.server_port, upload.VPS[0], request)
        self.assertEqual(status, 200)
        upload.verify_receipt(upload.VPS, request, receipt, self.service, clock=self.clock)
        observed = []

        def replay(_, __, raw):
            observed.append(load_wire(raw)['binding']['nonce'])
            return receipt

        with serve(replay) as server:
            self.vps_port = server.server_port
            self.assertEqual(self._submit(cap), (503, b''))
        self.assertNotEqual(observed, [load_wire(request)['binding']['nonce']])
        self.assertEqual(len(observed), 1)
        self.assertEqual(self._submit(cap), (503, b''))


    def test_absolute_loopback_deadline_rejects_a_trickled_vps_receipt(self):
        account = self._account()
        cap = self._issue(account, self._reservation(account))
        with serve(self._vps, chunk_delay=0.02) as slow_vps:
            self.vps_port = slow_vps.server_port
            start = time.monotonic()
            self.assertEqual(self._submit(cap), (503, b''))
            elapsed = time.monotonic() - start
            self.assertGreaterEqual(elapsed, upload.VPS_TIMEOUT - 0.1)
            self.assertLess(elapsed, upload.VPS_TIMEOUT + 0.9)


if __name__ == '__main__':
    unittest.main()
