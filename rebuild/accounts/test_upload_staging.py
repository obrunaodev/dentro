"""Verify durable quarantine pins with separate workers, PostgreSQL and SeaweedFS."""
from contextlib import contextmanager
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import socket
from tempfile import TemporaryDirectory
import time
import unittest
import uuid

import psycopg
from rebuild.delivery.contract import canonical

from rebuild.storage import verify as s3
from rebuild.accounts import private_authority as authority, store, upload_capability as upload
from rebuild.accounts import test_upload_quarantine as f42
from rebuild.accounts import upload_quarantine as quarantine
from rebuild.accounts.upload_staging import DurableStageStore, Stage, StageConflict, StageUnavailable
from rebuild.accounts.work_quota import Limits, Work, reserve

VPS_DSN = ('host=dentro-rebuild-b11-f4320261117-vps-db-1 port=5432 '
           'dbname=dentro_vps user=dentro_vps_app')
IAIA_DSN = ('host=dentro-rebuild-b11-f4320261117-iaia-db-1 port=5432 '
            'dbname=dentro_iaia user=dentro_iaia_app')
LIMITS = Limits(30, 200_000, 80, 60)
TABLE = 'public.dentro_iaia_upload_stage'
REF = 'owner_id=%s AND object_id=%s AND generation=%s AND authorization_revision=%s'


def connect_iaia():
    return psycopg.connect(IAIA_DSN, password=Path('/run/f43-iaia-password').read_text().strip(),
                           connect_timeout=2, options='-c statement_timeout=2000 -c lock_timeout=1000')


def _ref(capability):
    claims = capability['claims']
    return tuple(claims[k] for k in ('owner_id', 'object_id', 'generation', 'authorization_revision'))


def _send(gateway, capability, body):
    writer, reader = socket.socketpair()
    with writer, reader:
        writer.sendall(body)
        writer.shutdown(socket.SHUT_WR)
        return gateway.accept(canonical(capability), 'application/pdf', len(body), reader)


def _assert_stage_lock_is_available(key):
    with connect_iaia() as connection:
        pending = connection.execute(f'SELECT state FROM {TABLE} WHERE storage_key=%s FOR UPDATE NOWAIT', (key,)).fetchone()
        if pending is None:
            raise AssertionError('The committed stage was not visible during storage I/O')


class _WorkerGateway(quarantine.FixtureQuarantine):
    def _request(self, method, scope, stage, deadline, *, file=None):
        if self.behavior != 'normal':
            _assert_stage_lock_is_available(stage.key)
        if method == 'PUT' and self.behavior in ('before-put', 'get-only'):
            os._exit(41 if self.behavior == 'before-put' else 44)
        status = super()._request(method, scope, stage, deadline, file=file)
        if method == 'PUT' and self.behavior == 'after-put':
            os._exit(42 if status == 200 else 43)
        return status


def _worker(options, capability, body, queue, behavior, barrier):
    scopes, spool, ip, port, fixture_key, service_key = options
    gateway = _WorkerGateway(scopes, spool, ip, port, lambda: fixture_key, lambda: service_key,
                             reservations=DurableStageStore(connect_iaia))
    gateway.behavior = behavior
    if barrier is not None:
        barrier.wait(8)
    try:
        queue.put(_send(gateway, capability, body))
    except (StageConflict, quarantine.QuarantineAbsent) as exc:
        queue.put(type(exc).__name__)


class _AbortTransaction(Exception):
    pass


class _RollbackConnection:
    def __init__(self, connection):
        self._connection = connection

    def __getattr__(self, key):
        return getattr(self._connection, key)

    @contextmanager
    def transaction(self):
        with self._connection.transaction():
            yield
            raise _AbortTransaction('Fixture rollback before commit')


class DurableUploadStageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('DATABASE_DSN') != VPS_DSN:
            raise RuntimeError('F4.3 requires its isolated VPS candidate')
        cls.ip = socket.gethostbyname('s3')
        if IPv4Address(cls.ip) not in IPv4Network('10.233.192.96/28'):
            raise RuntimeError('F4.3 requires its isolated S3 client network')
        for source in (f42.connect, connect_iaia):
            with source() as connection:
                version = int(connection.execute('SHOW server_version_num').fetchone()[0])
                if not 160000 <= version < 170000:
                    raise RuntimeError('F4.3 requires PostgreSQL 16 on both sides')
        owners = ('owner-a', 'owner-b')
        cls.credentials = [json.loads((Path('/run/f43-identities') / (name + '.json')).read_bytes()) for name in owners]
        cls.accounts = [f42.UploadQuarantineTests._account() for _ in owners]

    def setUp(self):
        self.origin_key, self.fixture_key, self.service_key = ((1, secrets.token_bytes(32)) for _ in range(3))
        self.vps = self.enterContext(f42.serve(self._vps))
        self.spool = Path(self.enterContext(TemporaryDirectory(prefix='f43-fixture-spool-')))
        self.buckets = sorted(quarantine.BUCKETS)
        self.scopes = {str(account[0]): (bucket, key) for account, bucket, key in
                       zip(self.accounts, self.buckets, self.credentials)}
        self.body, self.changed = f42._pdf('durable fixture A'), f42._pdf('durable fixture B')
        self.processes = multiprocessing.get_context('spawn')

    def _vps(self, method, target, raw):
        return upload.vps_preflight(method, target, raw, f42.connect, lambda: self.origin_key, lambda: self.service_key)

    def _issue(self, owner=0, *, same_object=None):
        account = self.accounts[owner]
        object_id = 'durable-' + uuid.uuid4().hex if same_object is None else same_object
        with f42.connect() as connection:
            hold = reserve(connection, *account[1:], uuid.uuid4(), Work('upload', object_id, 1, 1024), LIMITS)
        return upload.issue_upload(f42.connect, *account[1:], hold.handle, uuid.uuid4(), lambda: self.origin_key)

    def _row(self, cap):
        with connect_iaia() as connection:
            return connection.execute(f'''SELECT storage_scope,storage_key,byte_count,content_digest,state,claimed_at,verified_at
                FROM {TABLE} WHERE {REF}''', _ref(cap)).fetchone()

    def _assert_vps_pending(self, cap):
        with f42.connect() as connection:
            row = connection.execute(f'''SELECT ready_message_id,content_digest,byte_count
                FROM public.dentro_app_private_object WHERE {REF}''', _ref(cap)).fetchone()
        self.assertEqual(row, (None, None, None))

    def _gateway(self, factory=connect_iaia, *, proxy_port=None, legacy=False):
        ip, port = (self.ip, 8333) if proxy_port is None else ('127.0.0.1', proxy_port)
        return quarantine.FixtureQuarantine(self.scopes, self.spool, ip, self.vps.server_port,
                                             lambda: self.fixture_key, lambda: self.service_key, s3_port=port,
                                             reservations=None if legacy else DurableStageStore(factory))

    def _launch(self, cap, body, behavior='normal', barrier=None):
        options = (self.scopes, self.spool, self.ip, self.vps.server_port, self.fixture_key, self.service_key)
        result = self.processes.Queue()
        self.addCleanup(result.close)
        process = self.processes.Process(target=_worker, args=(options, cap, body, result, behavior, barrier))
        process.start()
        self.addCleanup(self._stop, process)
        return process, result

    @staticmethod
    def _stop(process):
        if process.is_alive():
            process.terminate()
        process.join(2)
        if not process.is_alive():
            process.close()

    def _exit(self, process, *, expected=0):
        process.join(24)
        self.assertFalse(process.is_alive(), 'The isolated gateway worker exceeded its bounded wait')
        self.assertEqual(process.exitcode, expected)

    def _revoke(self, cap):
        owner, _, _, revision = _ref(cap)
        with f42.connect() as connection:
            authority.revoke_authorization(connection, uuid.UUID(owner), revision)

    def _download(self, row, owner=0):
        return s3.request('GET', f'/{row[0]}/{row[1]}', self.credentials[owner])[:2]

    def test_restart_cut_before_put_retains_pending_and_get_only_retry_observes_404(self):
        cap = self._issue()
        cut, _ = self._launch(cap, self.body, 'before-put')
        self._exit(cut, expected=41)
        row = self._row(cap)
        self.assertEqual((row[4], row[6]), ('pending', None))
        self.assertEqual(self._download(row)[0], 404)
        stage = Stage(row[1], row[2], row[3])
        with self.assertRaises(quarantine.QuarantineError) as denied:
            self._gateway()._store_and_verify((row[0], self.credentials[1]), stage, False, None,
                                              time.monotonic() + 3)
        self.assertIs(type(denied.exception), quarantine.QuarantineError)
        for value in (stage.key, stage.checksum, *self.credentials[1].values()):
            self.assertNotIn(value, str(denied.exception))
        again, result = self._launch(cap, self.body, 'get-only')
        self._exit(again)
        self.assertEqual(result.get(timeout=2), 'QuarantineAbsent')
        self.assertEqual(self._row(cap), row)
        self._assert_vps_pending(cap)

    def test_restart_cut_after_put_recovers_existing_bytes_without_another_put(self):
        cap = self._issue()
        cut, _ = self._launch(cap, self.body, 'after-put')
        self._exit(cut, expected=42)
        before = self._row(cap)
        self.assertEqual((before[4], before[6], self._download(before)), ('pending', None, (200, self.body)))
        receipts = []
        for _ in range(2):
            retry, result = self._launch(cap, self.body, 'get-only')
            self._exit(retry)
            self.assertEqual(result.get(timeout=2), {'state': 'quarantined', 'byte_count': len(self.body)})
            receipts.append(self._row(cap))
        after, replay = receipts
        self.assertEqual(after, replay)
        self.assertEqual(after[:4], before[:4])
        self.assertEqual((after[4], after[5]), ('quarantined', before[5]))
        self.assertIsNotNone(after[6])
        self._assert_vps_pending(cap)

    def test_two_independent_processes_compete_and_preserve_first_bytes(self):
        first = self._issue()
        barrier = self.processes.Barrier(2)
        bodies = (self.body, self.changed)
        attempts = [self._launch(first, body, barrier=barrier) for body in bodies]
        for process, _ in attempts:
            self._exit(process)
        outcomes = [result.get(timeout=2) for _, result in attempts]
        accepted = {'state': 'quarantined', 'byte_count': len(self.body)}
        self.assertCountEqual(outcomes, ['StageConflict', accepted])
        after = self._row(first)
        self.assertRegex(after[1], r'^f43-quarantine/[0-9a-f]{32}$')
        self.assertEqual(self._download(after), (200, bodies[outcomes.index(accepted)]))
        self.assertEqual(self._download(after, owner=1)[0], 403)
        self.assertEqual(after[3], sha256(bodies[outcomes.index(accepted)]).hexdigest())
        self.assertEqual(after[4], 'quarantined')
        self._assert_vps_pending(first)

    def test_owner_scope_and_exact_compare_and_swap_refuse_mismatched_pins(self):
        name = 'shared-logical-name'
        first, second = self._issue(same_object=name), self._issue(1, same_object=name)
        for cap in (first, second):
            self.assertEqual(_send(self._gateway(), cap, self.body)['state'], 'quarantined')
        a, b = self._row(first), self._row(second)
        self.assertNotEqual(a[1], b[1])
        self.assertEqual((a[0], b[0]), tuple(self.buckets))
        self.assertEqual(self._download(b, owner=1), (200, self.body))
        tracker = DurableStageStore(connect_iaia)
        deadline = time.monotonic() + 4
        with self.assertRaises(StageConflict):
            tracker.claim(_ref(first), b[0], a[2], a[3], deadline)
        with self.assertRaises(StageConflict):
            tracker.mark_quarantined(_ref(first), a[0], Stage(b[1], a[2], a[3]), deadline)
        self.assertEqual((self._row(first), self._row(second)), (a, b))

    def test_revocation_after_successful_put_leaves_only_pending_quarantine_bytes(self):
        cap = self._issue()
        with f42._s3_proxy(after_put=lambda: self._revoke(cap)) as (port, events):
            with self.assertRaises(store.Denied):
                _send(self._gateway(proxy_port=port), cap, self.body)
            self.assertEqual(events, [('PUT', 200), ('GET', 200)])
        row = self._row(cap)
        self.assertEqual((row[4], row[6], self._download(row)), ('pending', None, (200, self.body)))
        with self.assertRaises(store.Denied):
            _send(self._gateway(), cap, self.body)
        self.assertEqual(self._row(cap), row)
        self._assert_vps_pending(cap)

    def test_insert_rollback_releases_claim_but_cas_rollback_requires_get_only_recovery(self):
        for fail_at in (1, 2):
            with self.subTest(fail_at=fail_at):
                cap = self._issue()
                calls = []

                @contextmanager
                def factory():
                    calls.append(1)
                    with connect_iaia() as connection:
                        yield _RollbackConnection(connection) if len(calls) == fail_at else connection

                with f42._s3_proxy() as (port, events):
                    with self.assertRaises(_AbortTransaction):
                        _send(self._gateway(factory, proxy_port=port), cap, self.body)
                    self.assertEqual(events, [] if fail_at == 1 else [('PUT', 200), ('GET', 200)])
                before = self._row(cap)
                if fail_at == 1:
                    self.assertIsNone(before)
                    mode = 'normal'
                else:
                    self.assertEqual((before[4], before[6], self._download(before)),
                                     ('pending', None, (200, self.body)))
                    mode = 'get-only'
                retry, result = self._launch(cap, self.body, mode)
                self._exit(retry)
                self.assertEqual(result.get(timeout=2), {'state': 'quarantined', 'byte_count': len(self.body)})
                after = self._row(cap)
                if before is not None:
                    self.assertEqual(after[:4], before[:4])
                self.assertEqual(after[4], 'quarantined')
                self._assert_vps_pending(cap)

    def test_contended_compare_and_swap_cannot_outlive_its_deadline(self):
        cap = self._issue()
        cut, _ = self._launch(cap, self.body, 'after-put')
        self._exit(cut, expected=42)
        before = self._row(cap)
        pin = Stage(before[1], before[2], before[3])
        tracker = DurableStageStore(connect_iaia)
        with connect_iaia() as blocker:
            blocker.execute(f'SELECT state FROM {TABLE} WHERE {REF} FOR UPDATE', _ref(cap))
            start = time.monotonic()
            with self.assertRaises((StageUnavailable, TimeoutError)) as failure:
                tracker.mark_quarantined(_ref(cap), before[0], pin, start + 0.25)
            self.assertLess(time.monotonic() - start, 1.25)
            self.assertNotIn(pin.key, str(failure.exception))
            self.assertNotIn(pin.checksum, str(failure.exception))
        self.assertEqual(self._row(cap), before)

    def test_f42_fixture_default_keeps_same_quarantine_receipt_without_iaia_claim(self):
        cap = self._issue()
        result = _send(self._gateway(legacy=True), cap, self.body)
        self.assertEqual(result, {'state': 'quarantined', 'byte_count': len(self.body)})
        self.assertIsNone(self._row(cap))
        self._assert_vps_pending(cap)


if __name__ == '__main__':
    unittest.main()
