"""Exercise staged private command durability on a dedicated VPS PostgreSQL candidate."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
from queue import Queue
import re
import runpy
import secrets
from threading import Barrier
import time
import unittest
from uuid import uuid4

from rebuild.catalog.database import connect
from rebuild.catalog.wire import validate_envelope
from rebuild.delivery.contract import canonical, digest, load_wire

from rebuild.accounts import private_authority as authority, store
from rebuild.accounts.account_erasure import request_account_erasure
from rebuild.accounts.security import token_digest
from rebuild.accounts.work_quota import Limits, Work, reserve


LIMITS = Limits(8, 2048, 24, 60)
DIGEST = sha256(b'verified attestation fixture').hexdigest()


class PrivateIngestOutboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        candidate = r'host=dentro-rebuild-b11-vpsingest[a-z0-9-]*-vps-db-1 port=5432 dbname=dentro_vps user=dentro_vps_app'
        if not re.fullmatch(candidate, os.environ.get('DATABASE_DSN', '')):
            raise unittest.SkipTest('Dedicated VPS ingest PostgreSQL candidate required')
        with connect('vps') as connection:
            version, = connection.execute("SELECT current_setting('server_version_num')::integer").fetchone()
        if not 160000 <= version < 170000:
            raise RuntimeError('PostgreSQL 16 is required')

    def account(self):
        login, password = 'ingest_' + uuid4().hex, secrets.token_urlsafe(24)
        with connect('vps') as connection:
            owner = store.create_account(connection, login, password, 'Private command fixture')
        token, csrf, _ = store.login_password(lambda: connect('vps'), login, password, None)
        return owner, token, csrf

    def upload(self, account, *, generation=1, staged=True, request_id=None, dispatched=True):
        request_id = uuid4() if request_id is None else request_id
        with connect('vps') as connection:
            reservation = reserve(connection, *account[1:], request_id, Work('upload', 'same-object', generation, 40), LIMITS)
            if not dispatched:
                return reservation.handle, None
            intent = authority.open_upload(connection, *account[1:], reservation.handle, uuid4())
            if staged:
                authority.record_staged(connection, intent.ref, intent.command_id, DIGEST, 20)
        return reservation.handle, intent

    def enqueue(self, account, handle):
        with connect('vps') as connection:
            return authority.queue_private_ingest(connection, *account[1:], handle)

    def checkpoint(self):
        with connect('vps') as connection:
            lane = connection.execute("SELECT allocated FROM public.dentro_app_command_lane WHERE stream='vps-commands'").fetchone()
            count, = connection.execute('SELECT count(*) FROM public.dentro_app_command_outbox').fetchone()
        return lane[0] if lane else 0, count

    def _blocked_enqueue(self, account, handle, pid):
        with connect('vps') as connection, connection.transaction():
            connection.execute("SET LOCAL lock_timeout='8s'")
            connection.execute("SET LOCAL statement_timeout='9s'")
            pid.put(connection.info.backend_pid)
            return authority.queue_private_ingest(connection, *account[1:], handle)

    def _wait_for_block(self, blocker, pid):
        worker_pid = pid.get(timeout=5)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            waiting, = blocker.execute('SELECT %s=ANY(pg_blocking_pids(%s))',
                                       (blocker.info.backend_pid, worker_pid)).fetchone()
            if waiting:
                return
            time.sleep(0.02)
        self.fail('Enqueue never waited on the expected PostgreSQL transaction')

    def test_concurrent_retries_save_one_exact_command_without_publishing(self):
        account, request = self.account(), uuid4()
        handle, intent = self.upload(account, request_id=request)
        with connect('vps') as connection:
            alias = reserve(connection, *account[1:], uuid4(), Work('upload', 'same-object', 1, 40), LIMITS)
        self.assertEqual(alias.handle, handle)
        before = self.checkpoint()
        start = Barrier(2, timeout=8)

        def enqueue(_):
            start.wait()
            return self.enqueue(account, handle)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, replay = pool.map(enqueue, range(2))
        self.assertEqual(first, replay)
        self.assertEqual(first, self.enqueue(account, handle))
        message = validate_envelope(load_wire(first))
        payload = {'owner_id': str(account[0]), 'object_id': 'same-object', 'generation': 1, 'authorization_revision': 1,
                   'content_digest': DIGEST, 'byte_count': 20, 'request_id': str(intent.command_id)}
        self.assertEqual(first, canonical({'schema_version': '1.0.0', 'message_id': str(intent.command_id),
            'kind': 'private_ingest', 'subject': 'vps-transfer', 'audience': 'iaia-transfer', 'stream': 'vps-commands',
            'sequence': before[0] + 1, 'payload_digest': digest(payload), 'payload': payload}))
        for secret in (*account[1:], str(handle), str(request)):
            self.assertNotIn(secret.encode(), first)
        self.assertEqual(self.checkpoint(), (before[0] + 1, before[1] + 1))
        with connect('vps') as connection:
            row = connection.execute('''SELECT sequence,envelope,envelope_digest FROM public.dentro_app_command_outbox
                WHERE message_id=%s''', (intent.command_id,)).fetchone()
            self.assertEqual(row, (message['sequence'], first, digest(message)))
            state = connection.execute('''SELECT p.ready_message_id,q.state FROM public.dentro_app_private_object p
                JOIN public.dentro_app_work_reservation q ON (q.owner_id,q.dispatch_id)=(p.owner_id,p.command_id)
                WHERE p.command_id=%s''', (intent.command_id,)).fetchone()
            self.assertEqual(state, (None, 'dispatched'))
            for method in ('download', 'citation'):
                with self.assertRaises(store.Denied):
                    authority.authorize_use(connection, intent.ref, method)

    def test_same_scope_and_request_for_different_owners_allocate_distinct_commands(self):
        accounts, request = (self.account(), self.account()), uuid4()
        handles = [self.upload(account, request_id=request)[0] for account in accounts]
        start, before = Barrier(2, timeout=8), self.checkpoint()

        def enqueue(index):
            start.wait()
            return load_wire(self.enqueue(accounts[index], handles[index]))

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(enqueue, range(2))
        self.assertNotEqual(first['message_id'], second['message_id'])
        self.assertEqual({first['sequence'], second['sequence']}, {before[0] + 1, before[0] + 2})
        self.assertEqual([item['payload']['owner_id'] for item in (first, second)],
                         [str(owner[0]) for owner in accounts])
        self.assertEqual(self.checkpoint(), (before[0] + 2, before[1] + 2))

        contract = Path(__file__).resolve().parents[2] / 'docs/verification/dentro-rebuild/contracts/transfer_contract.py'
        inbox = runpy.run_path(str(contract))['ReferenceInbox']('iaia-transfer')
        context = {'service': 'vps-transfer', 'audience': 'iaia-transfer', 'stream': 'vps-commands',
                   'method': 'deliver', 'kinds': ['private_ingest'], 'issued_at': 90, 'expires_at': 110,
                   'credential_epoch': 1, 'current_epoch': 1}
        with connect('vps') as connection:
            sent = connection.execute('SELECT envelope FROM public.dentro_app_command_outbox ORDER BY sequence').fetchall()
        receipts = {}
        for raw, in sent:
            receipt = inbox.receive(load_wire(raw), context)
            receipts[receipt['message_id']] = receipt
        for message in (first, second):
            self.assertEqual(message['payload']['request_id'], message['message_id'])
            self.assertEqual(receipts[message['message_id']]['disposition'], 'applied')
            self.assertEqual(inbox.state['jobs'][message['message_id']], message['payload'])
        self.assertEqual(inbox.state['cursor'], before[0] + 2)

    def test_requires_live_csrf_dispatched_exact_staged_generation_and_owner(self):
        account, other = self.account(), self.account()
        old, _ = self.upload(account)
        unverified, _ = self.upload(account, generation=2, staged=False)
        reserved, _ = self.upload(account, generation=3, dispatched=False)
        verified, _ = self.upload(other)
        before = self.checkpoint()
        for caller, csrf, handle in (
            (account, account[2], old), (account, account[2], unverified),
            (account, account[2], reserved), (account, account[2], verified),
            (other, other[2], uuid4()), (other, None, verified), (other, '0' * 64, verified),
        ):
            with self.subTest(handle=handle, owner=caller[0]), connect('vps') as connection:
                with self.assertRaises(store.Denied):
                    authority.queue_private_ingest(connection, caller[1], csrf, handle)
        self.assertEqual(self.checkpoint(), before)

    def test_rollback_keeps_attested_metadata_and_reuses_uncommitted_sequence(self):
        account = self.account()
        handle, intent = self.upload(account)
        before = self.checkpoint()
        with connect('vps') as connection, connection.transaction(force_rollback=True):
            aborted = authority.queue_private_ingest(connection, *account[1:], handle)
        self.assertEqual(self.checkpoint(), before)
        with connect('vps') as connection:
            row = connection.execute('''SELECT content_digest,byte_count,ready_message_id
                FROM public.dentro_app_private_object WHERE command_id=%s''', (intent.command_id,)).fetchone()
        self.assertEqual(row, (DIGEST, 20, None))
        self.assertEqual(self.enqueue(account, handle), aborted)
        self.assertEqual(self.checkpoint(), (before[0] + 1, before[1] + 1))

    def test_waiting_enqueue_rechecks_authorization_revocation(self):
        account = self.account()
        handle, _ = self.upload(account)
        before, pid = self.checkpoint(), Queue()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with connect('vps') as blocker, blocker.transaction():
                self.assertEqual(authority.revoke_authorization(blocker, account[0], 1), 2)
                enqueue = pool.submit(self._blocked_enqueue, account, handle, pid)
                self._wait_for_block(blocker, pid)
            with self.assertRaises(store.Denied):
                enqueue.result(timeout=5)
        self.assertEqual(self.checkpoint(), before)

    def test_replay_rejects_erasure_and_preserves_committed_command(self):
        account = self.account()
        handle, intent = self.upload(account)
        original = self.enqueue(account, handle)
        before = self.checkpoint()
        with connect('vps') as connection:
            request_account_erasure(connection, *account[1:], uuid4())
        with self.assertRaises(store.Denied):
            self.enqueue(account, handle)
        with connect('vps') as connection:
            row = connection.execute('''SELECT envelope FROM public.dentro_app_command_outbox
                WHERE message_id=%s''', (intent.command_id,)).fetchone()
        self.assertEqual(row, (original,))
        self.assertEqual(self.checkpoint(), before)

    def test_session_expires_while_waiting_for_command_lane(self):
        lane_owner, account = self.account(), self.account()
        self.enqueue(lane_owner, self.upload(lane_owner)[0])
        handle, _ = self.upload(account)
        before, pid = self.checkpoint(), Queue()
        with connect('vps') as connection:
            expires, = connection.execute('''UPDATE public.dentro_app_account_session
                SET expires_at=clock_timestamp()+interval '3 seconds' WHERE token_digest=%s RETURNING expires_at''',
                (token_digest(account[1]),)).fetchone()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with connect('vps') as blocker:
                blocker.execute("SELECT allocated FROM public.dentro_app_command_lane WHERE stream='vps-commands' FOR UPDATE")
                enqueue = pool.submit(self._blocked_enqueue, account, handle, pid)
                self._wait_for_block(blocker, pid)
                blocker.execute("SELECT pg_sleep(greatest(extract(epoch FROM %s - clock_timestamp()),0)+0.02)", (expires,))
            with self.assertRaises(store.Denied):
                enqueue.result(timeout=5)
        self.assertEqual(self.checkpoint(), before)

    def test_replay_conflicts_if_staged_intent_differs(self):
        account = self.account()
        handle, intent = self.upload(account)
        original = self.enqueue(account, handle)
        before = self.checkpoint()
        with connect('vps') as connection, connection.transaction(force_rollback=True):
            connection.execute('''UPDATE public.dentro_app_private_object SET byte_count=21 WHERE command_id=%s''',
                               (intent.command_id,))
            with self.assertRaises(store.Conflict):
                authority.queue_private_ingest(connection, *account[1:], handle)
        self.assertEqual(self.checkpoint(), before)
        self.assertEqual(self.enqueue(account, handle), original)
