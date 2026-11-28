"""Verify the local erasure fence on a disposable VPS PostgreSQL authority."""

from concurrent.futures import ThreadPoolExecutor
import os
import re
import secrets
from threading import Barrier
import unittest
from uuid import uuid4

from rebuild.catalog.database import connect
from rebuild.catalog.wire import VERSION
from rebuild.delivery.contract import digest

from rebuild.accounts.account_erasure import read_account_erasure, request_account_erasure
from rebuild.accounts.private_authority import authorize_use, open_upload, queue_private_ingest, receive_ready, record_staged
from rebuild.accounts.store import Denied, create_account, identity, login_password
from rebuild.accounts.work_quota import Limits, Work, reserve


class AccountErasureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        candidate = r'host=dentro-rebuild-b11-vpserasure[a-z0-9-]*-vps-db-1 port=5432 dbname=dentro_vps user=dentro_vps_app'
        if not re.fullmatch(candidate, os.environ.get('DATABASE_DSN', '')):
            raise unittest.SkipTest('Dedicated VPS erasure PostgreSQL candidate required')
        with connect('vps') as connection:
            version, = connection.execute("SELECT current_setting('server_version_num')::integer").fetchone()
        if not 160000 <= version < 170000:
            raise RuntimeError('PostgreSQL 16 is required')

    def account(self):
        login, password = 'erase_' + uuid4().hex, secrets.token_urlsafe(24)
        with connect('vps') as connection:
            owner_id = create_account(connection, login, password, 'Erasure fixture')
        token, csrf, _ = login_password(lambda: connect('vps'), login, password, None)
        return owner_id, token, csrf, login, password

    def upload(self, token, csrf):
        with connect('vps') as connection:
            item = reserve(connection, token, csrf, uuid4(), Work('upload', 'same-file', 1, 32), Limits(2, 64, 8, 60))
            return open_upload(connection, token, csrf, item.handle, uuid4()), item.handle

    def staged(self, upload, token, csrf, handle):
        with connect('vps') as connection:
            bound = record_staged(connection, upload.ref, upload.command_id, 'a' * 64, 20)
            queue_private_ingest(connection, token, csrf, handle)
            sequence, = connection.execute('''SELECT COALESCE((SELECT cursor FROM dentro_app_transfer_lane
                WHERE stream='iaia-events'),0)+1''').fetchone()
        payload = {key: value for key, value in bound.items() if key != 'request_id'}
        payload['command_id'] = str(upload.command_id)
        return {'schema_version': VERSION, 'message_id': str(uuid4()), 'kind': 'private_ready',
                'subject': 'iaia-transfer', 'audience': 'vps-transfer', 'stream': 'iaia-events',
                'sequence': sequence, 'payload_digest': digest(payload), 'payload': payload}

    def ready(self, message):
        context = {'service': 'iaia-transfer', 'audience': 'vps-transfer', 'stream': 'iaia-events',
                   'method': 'deliver', 'kinds': ['private_ready'], 'issued_at': 100, 'expires_at': 105,
                   'credential_epoch': 1, 'current_epoch': 1}
        with connect('vps') as connection:
            return receive_ready(connection, message, context, now=101)

    def test_fence_revokes_all_sessions_and_pending_private_authority(self):
        owner, token, csrf, login, password = self.account()
        other, other_token, other_csrf, _, _ = self.account()
        second_token, _, _ = login_password(lambda: connect('vps'), login, password, None)
        upload, _ = self.upload(token, csrf)
        other_upload, _ = self.upload(other_token, other_csrf)
        request = uuid4()
        with connect('vps') as connection:
            intent = request_account_erasure(connection, token, csrf, request)
        self.assertEqual((intent.owner_id, intent.authorization_revision, intent.deletion_revision), (owner, 2, 1))
        with self.assertRaises(Denied):
            login_password(lambda: connect('vps'), login, password, None)
        with connect('vps') as connection:
            for old_token in (token, second_token):
                with self.assertRaises(Denied):
                    identity(connection, old_token)
            for method in ('upload', 'finalize', 'download', 'citation'):
                with self.assertRaises(Denied):
                    authorize_use(connection, upload.ref, method)
            with self.assertRaises(Denied):
                record_staged(connection, upload.ref, upload.command_id, 'a' * 64, 20)
            self.assertEqual(read_account_erasure(connection, owner, request), intent)
            self.assertIsNone(read_account_erasure(connection, other, request))
            self.assertEqual(identity(connection, other_token)[0], other)
            self.assertEqual(record_staged(connection, other_upload.ref, other_upload.command_id, 'a' * 64, 20)['byte_count'], 20)
            state, revoked = connection.execute('''SELECT a.disabled_at,count(s.revoked_at) FROM dentro_app_account a
                JOIN dentro_app_account_session s USING (owner_id) WHERE a.owner_id=%s GROUP BY a.disabled_at''', (owner,)).fetchone()
            self.assertEqual((state, revoked), (intent.requested_at, 2))

    def test_rollback_and_untrusted_csrf_leave_authority_unchanged(self):
        owner, token, csrf, _, _ = self.account()
        request = uuid4()
        with connect('vps') as connection:
            for invalid in (None, '0' * 64):
                with self.assertRaises(Denied):
                    request_account_erasure(connection, token, invalid, request)
            with connection.transaction(force_rollback=True):
                intent = request_account_erasure(connection, token, csrf, request)
                self.assertEqual(read_account_erasure(connection, owner, request), intent)
                with self.assertRaises(Denied):
                    identity(connection, token)
            self.assertIsNone(read_account_erasure(connection, owner, request))
            self.assertEqual(identity(connection, token)[0], owner)

    def test_fence_keeps_ready_receipt_history_without_granting_access(self):
        for first in ('deletion', 'ready'):
            with self.subTest(first=first):
                owner, token, csrf, _, _ = self.account()
                upload, handle = self.upload(token, csrf)
                message = self.staged(upload, token, csrf, handle)
                if first == 'ready':
                    original = self.ready(message)
                    self.assertEqual(original['disposition'], 'applied')
                    with connect('vps') as connection:
                        authorize_use(connection, upload.ref, 'download')
                with connect('vps') as connection:
                    request_account_erasure(connection, token, csrf, uuid4())
                receipt = self.ready(message)
                if first == 'deletion':
                    self.assertEqual(receipt['disposition'], 'denied')
                else:
                    self.assertEqual(receipt, original)
                with connect('vps') as connection:
                    with self.assertRaises(Denied):
                        authorize_use(connection, upload.ref, 'download')
                    ready_id, = connection.execute('''SELECT ready_message_id FROM dentro_app_private_object
                        WHERE owner_id=%s AND object_id=%s AND generation=%s''',
                        (owner, upload.ref.object_id, upload.ref.generation)).fetchone()
                    self.assertEqual(str(ready_id) if ready_id is not None else None,
                                     message['message_id'] if first == 'ready' else None)

    def test_concurrent_retries_preserve_one_canonical_command(self):
        owner, token, csrf, _, _ = self.account()
        request = uuid4()
        start = Barrier(2, timeout=5)

        def fence():
            with connect('vps') as connection:
                start.wait()
                try:
                    return request_account_erasure(connection, token, csrf, request)
                except Denied:
                    return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: fence(), range(2)))
        committed = [intent for intent in results if intent is not None]
        self.assertEqual(len(committed), 1)
        with connect('vps') as connection:
            self.assertEqual(read_account_erasure(connection, owner, request), committed[0])
            self.assertIsNone(read_account_erasure(connection, owner, uuid4()))
            with self.assertRaises(Denied):
                request_account_erasure(connection, token, csrf, uuid4())
