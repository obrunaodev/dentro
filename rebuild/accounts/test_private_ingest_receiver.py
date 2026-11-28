"""Exercise ordered private ingest against independent disposable PostgreSQL authorities."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from queue import Queue
import re
import secrets
from socket import socket
import unittest
from uuid import uuid4

import psycopg
from rebuild.catalog.database import connect
from rebuild.delivery.ordered_inbox import SequenceGap
from rebuild.catalog.wire import validate_ack
from rebuild.delivery.contract import ContractError, canonical, digest, load_wire

from rebuild.accounts import ingest_authority, private_authority, private_ingest_receiver as receiver
from rebuild.accounts import test_private_ingest_outbox as fixture, upload_capability as protocol
from rebuild.accounts import test_private_authority as lock_fixture
from rebuild.accounts.account_erasure import request_account_erasure
from rebuild.accounts.store import Denied
from rebuild.accounts.test_upload_capability import serve


class IngestReceiverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.PrivateIngestOutboxTests.setUpClass()
        host = re.fullmatch(r'host=(dentro-rebuild-b11-vpsingest[a-z0-9-]*)-vps-db-1 .*', os.environ['DATABASE_DSN'])
        cls.host = host[1] + '-iaia-db-1'
        cls.password = Path(os.environ['IAIA_DATABASE_PASSWORD_FILE']).read_text().strip()
        if not re.fullmatch(r'[a-f0-9]{64}', cls.password):
            raise RuntimeError('An isolated iaia app credential is required')
        with cls.iaia() as connection:
            version, = connection.execute('SHOW server_version_num').fetchone()
            if not 160000 <= int(version) < 170000:
                raise RuntimeError('PostgreSQL 16 is required on iaia')
            connection.execute('''INSERT INTO public.dentro_iaia_command_lane(stream,cursor)
                VALUES ('vps-commands',0) ON CONFLICT DO NOTHING''')

    @classmethod
    def iaia(cls):
        return psycopg.connect(host=cls.host, port=5432, dbname='dentro_iaia', user='dentro_iaia_app',
                               password=cls.password, connect_timeout=2,
                               options='-c statement_timeout=5000 -c lock_timeout=4000')

    def setUp(self):
        self.now, self.calls = 100, 0
        self.delivery, self.challenge, self.decision = [(1, secrets.token_bytes(32)) for _ in range(3)]
        self.creds = (lambda: self.delivery, lambda: self.challenge, lambda: self.decision)
        self.clock = lambda: self.now
        self.fixture = fixture.PrivateIngestOutboxTests()
        self.on_lookup = lambda: None
        self.vps = self.enterContext(serve(self._vps))

    def _vps(self, method, path, raw):
        self.calls += 1
        self.on_lookup()
        return ingest_authority.vps_ingest_decision(method, path, raw, lambda: connect('vps'),
                                                   *self.creds[1:], clock=self.clock)

    def _command(self, *, stage=True):
        account = self.fixture.account()
        handle, upload = self.fixture.upload(account)
        message = load_wire(self.fixture.enqueue(account, handle))
        if stage:
            self._stage(message['payload'])
        return account, upload, message

    def _stage(self, payload, *, verified=True):
        keys = ('owner_id', 'object_id', 'generation', 'authorization_revision', 'content_digest', 'byte_count')
        with self.iaia() as connection:
            connection.execute('''INSERT INTO public.dentro_iaia_upload_stage
                (owner_id,object_id,generation,authorization_revision,content_digest,byte_count,
                 storage_scope,storage_key,state,verified_at)
                VALUES (%s,%s,%s,%s,%s,%s,'ingest-fixture',%s,%s,
                        CASE WHEN %s THEN clock_timestamp() END)''',
                (*[payload[key] for key in keys], 'f43-quarantine/' + uuid4().hex,
                 'quarantined' if verified else 'pending', verified))

    def _deliver(self, message, *, raw=None, port=None, fail_before_commit=False, pid=None):
        if raw is None:
            raw = receiver.signed_delivery(message, self.creds[0], clock=self.clock)
        with self.iaia() as connection:
            if pid is not None:
                pid.put(connection.info.backend_pid)
            return receiver.receive_private_ingest(connection, 'POST', receiver.PATH, raw,
                self.vps.server_port if port is None else port, *self.creds,
                clock=self.clock, fail_before_commit=fail_before_commit)

    def _state(self):
        with self.iaia() as connection:
            return connection.execute('''SELECT cursor,blocked_through,
                (SELECT count(*) FROM public.dentro_iaia_command_inbox),
                (SELECT count(*) FROM public.dentro_iaia_private_ingest_intent)
                FROM public.dentro_iaia_command_lane WHERE stream='vps-commands' ''').fetchone()

    def test_exact_intent_and_lost_ack_replay_without_vps_network(self):
        _, _, message = self._command()
        before = self._state()

        def assert_unlocked():
            with self.iaia() as probe:
                probe.execute('SELECT cursor FROM public.dentro_iaia_command_lane FOR UPDATE NOWAIT')
                probe.execute('''SELECT 1 FROM public.dentro_iaia_upload_stage
                    WHERE owner_id=%s FOR UPDATE NOWAIT''', (message['payload']['owner_id'],))
        self.on_lookup = assert_unlocked
        ack = self._deliver(message)
        claims = {'service': 'iaia-transfer', 'audience': 'vps-transfer', 'stream': 'vps-commands', 'method': 'ack',
                  'kinds': ['private_ingest'], 'issued_at': 99, 'expires_at': 101,
                  'credential_epoch': 1, 'current_epoch': 1}
        self.assertEqual(validate_ack(ack, message, claims, now=self.now)['disposition'], 'applied')
        with socket() as unavailable:
            unavailable.bind(('127.0.0.1', 0))
            self.assertEqual(self._deliver(message, port=unavailable.getsockname()[1]), ack)
        self.assertEqual(self.calls, 1)
        self.assertEqual(self._state(), (message['sequence'], before[1], before[2] + 1, before[3] + 1))
        with self.iaia() as connection:
            row = connection.execute('''SELECT request_id::text,owner_id::text,object_id,generation,
                authorization_revision,content_digest,byte_count FROM public.dentro_iaia_private_ingest_intent
                WHERE command_id=%s''', (message['message_id'],)).fetchone()
            self.assertEqual(row, tuple(message['payload'][key] for key in (
                'request_id', 'owner_id', 'object_id', 'generation', 'authorization_revision', 'content_digest', 'byte_count')))
        changed = {**message['payload'], 'content_digest': 'f' * 64}
        with self.assertRaisesRegex(ContractError, 'Conflicting message identity'):
            self._deliver({**message, 'payload': changed, 'payload_digest': digest(changed)})

    def test_dropped_loopback_ack_replays_after_delivery_credential_rotation(self):
        _, _, message = self._command()
        first_raw, committed = receiver.signed_delivery(message, self.creds[0], clock=self.clock), []

        def accept(method, path, raw):
            with self.iaia() as connection:
                result = receiver.receive_private_ingest(connection, method, path, raw, self.vps.server_port,
                                                         *self.creds, clock=self.clock)
            committed.append(result)
            return None if len(committed) == 1 else canonical(result)

        with serve(accept) as ingress:
            def deliver(raw):
                return protocol._post_fixture(ingress.server_port, receiver.PATH, raw, None)

            with self.assertRaises(protocol.AuthorityUnavailable):
                deliver(first_raw)
            self.delivery = (2, secrets.token_bytes(32))
            with self.assertRaises(Denied):
                deliver(first_raw)
            second_raw = receiver.signed_delivery(message, self.creds[0], clock=self.clock)
            self.assertEqual(load_wire(deliver(second_raw)), committed[0])
        self.assertEqual(committed, [committed[0]] * 2)
        self.assertEqual(self.calls, 1)

    def test_gap_holds_cursor_and_never_contacts_vps_until_catchup(self):
        _, _, first = self._command()
        _, _, second = self._command()
        before = self._state()
        with self.assertRaises(SequenceGap):
            self._deliver(second)
        self.assertEqual(self.calls, 0)
        self.assertEqual(self._state(), (before[0], second['sequence'], *before[2:]))
        self.assertEqual(self._deliver(first)['disposition'], 'applied')
        self.assertEqual(self._deliver(second)['disposition'], 'applied')
        self.assertEqual(self._state(), (second['sequence'], second['sequence'], before[2] + 2, before[3] + 2))
        with self.assertRaisesRegex(ContractError, 'Transfer sequence conflict'):
            self._deliver({**first, 'message_id': str(uuid4())})

    def test_precommit_failure_and_vps_unavailability_leave_no_partial_state(self):
        _, _, message = self._command()
        before = self._state()
        with socket() as unavailable:
            unavailable.bind(('127.0.0.1', 0))
            with self.assertRaises(protocol.AuthorityUnavailable):
                self._deliver(message, port=unavailable.getsockname()[1])
        self.assertEqual(self._state(), before)
        with self.assertRaisesRegex(RuntimeError, 'Injected precommit failure'):
            self._deliver(message, fail_before_commit=True)
        self.assertEqual(self._state(), before)
        self.assertEqual(self._deliver(message)['disposition'], 'applied')

    def test_postgres_backend_termination_rolls_back_the_inflight_authorized_command(self):
        _, _, message = self._command()
        before, pid = self._state(), Queue()
        with ThreadPoolExecutor(max_workers=1) as worker:
            with self.iaia() as blocker:
                blocker.execute('''SELECT 1 FROM public.dentro_iaia_upload_stage
                    WHERE owner_id=%s FOR UPDATE''', (message['payload']['owner_id'],))
                delivery = worker.submit(self._deliver, message, pid=pid)
                waiter = lock_fixture.PrivateAuthorityTests()._wait_for_lock(blocker, pid, blocker.info.backend_pid)
                self.assertTrue(blocker.execute('SELECT pg_terminate_backend(%s)', (waiter,)).fetchone()[0])
                with self.assertRaises(psycopg.OperationalError):
                    delivery.result(timeout=5)
        self.assertEqual(self._state(), before)
        self.assertEqual(self._deliver(message)['disposition'], 'applied')

    def test_wrong_owner_pending_and_wrong_digest_quarantine_hold_until_exact(self):
        _, _, message = self._command(stage=False)
        before, payload = self._state(), message['payload']
        self._stage({**payload, 'owner_id': str(uuid4())})
        with self.assertRaises(receiver.IngestHeld):
            self._deliver(message)
        self._stage({**payload, 'content_digest': 'f' * 64}, verified=False)
        with self.assertRaises(receiver.IngestHeld):
            self._deliver(message)
        with self.iaia() as connection:
            connection.execute('''UPDATE public.dentro_iaia_upload_stage SET state='quarantined',
                verified_at=clock_timestamp() WHERE owner_id=%s''', (payload['owner_id'],))
        with self.assertRaises(receiver.IngestHeld):
            self._deliver(message)
        self.assertEqual(self._state(), before)
        with self.iaia() as connection:
            connection.execute('''UPDATE public.dentro_iaia_upload_stage SET content_digest=%s WHERE owner_id=%s''',
                               (payload['content_digest'], payload['owner_id']))
        self.assertEqual(self._deliver(message)['disposition'], 'applied')

    def test_vps_revocation_erasure_and_superseded_generation_produce_durable_denials(self):
        for invalidation in ('revocation', 'erasure', 'supersession'):
            with self.subTest(invalidation=invalidation):
                account, _, message = self._command()
                before = self._state()
                if invalidation == 'supersession':
                    self._stage({**message['payload'], 'generation': 2})
                    with self.assertRaises(receiver.IngestHeld):
                        self._deliver(message)
                    self.fixture.upload(account, generation=2, staged=False)
                else:
                    with connect('vps') as connection:
                        if invalidation == 'revocation':
                            private_authority.revoke_authorization(connection, account[0], 1)
                        else:
                            request_account_erasure(connection, *account[1:], uuid4())
                denied = self._deliver(message)
                self.assertEqual(denied['disposition'], 'denied')
                self.assertEqual(self._deliver(message), denied)
                self.assertEqual(self._state(), (message['sequence'], before[1], before[2] + 1, before[3]))

    def test_malicious_json_wrong_service_and_unknown_scope_advance_nothing(self):
        _, _, message = self._command()
        before = self._state()
        raw = receiver.signed_delivery(message, self.creds[0], clock=self.clock)
        forged = load_wire(raw)
        forged['claims']['command']['payload']['storage_key'] = 'disallowed'
        forged['signature'] = protocol._sign(self.delivery[1], receiver._DOMAIN, forged['claims'])
        for malicious in (canonical(forged), raw + b' ', b'{"claims":{},"claims":{}}', b' ' * 2049):
            with self.assertRaises(ContractError):
                self._deliver(message, raw=malicious)
        wrong = receiver.signed_delivery(message, self.creds[1], clock=self.clock)
        with self.assertRaises(Denied):
            self._deliver(message, raw=wrong)
        self.assertEqual(self.calls, 0)
        alternate = {**message['payload'], 'owner_id': str(uuid4())}
        with self.assertRaises(protocol.AuthorityUnavailable):
            self._deliver({**message, 'payload': alternate, 'payload_digest': digest(alternate)})
        self.assertEqual(self._state(), before)
        self.assertEqual(self._deliver(message)['disposition'], 'applied')

    def test_delivery_expiry_while_waiting_for_verified_quarantine_rolls_back(self):
        _, _, message = self._command()
        before, pid = self._state(), Queue()
        with ThreadPoolExecutor(max_workers=1) as worker:
            with self.iaia() as blocker:
                blocker.execute('''SELECT 1 FROM public.dentro_iaia_upload_stage
                    WHERE owner_id=%s FOR UPDATE''', (message['payload']['owner_id'],))
                delivery = worker.submit(self._deliver, message, pid=pid)
                self.fixture._wait_for_block(blocker, pid)
                self.now += protocol.REQUEST_LIFETIME
            with self.assertRaises(Denied):
                delivery.result(timeout=5)
        self.assertEqual(self._state(), before)
        self.assertEqual(self._deliver(message)['disposition'], 'applied')
