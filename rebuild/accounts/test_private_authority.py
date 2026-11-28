"""Exercise private publication and its revocation fence on isolated PostgreSQL 16."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Queue
import secrets
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from rebuild.catalog.api import transfer
from rebuild.catalog.auth import headers
from rebuild.catalog.database import connect as connect_side
from rebuild.catalog.receiver import receive
from rebuild.delivery.ordered_inbox import SequenceGap
from starlette.requests import Request
from rebuild.catalog.wire import SCHEMAS
from rebuild.delivery.contract import ContractError, canonical, check, digest, load_wire

from rebuild.accounts import private_authority as authority, store
from rebuild.accounts.work_quota import Limits, Work, reserve, status


NOW = 100
CONTEXT = {'service': 'iaia-transfer', 'audience': 'vps-transfer', 'method': 'deliver',
           'stream': 'iaia-events', 'kinds': ['private_ready'], 'issued_at': NOW - 1,
           'expires_at': NOW + 60, 'credential_epoch': 2, 'current_epoch': 2}
BYTES = b'private test bytes'
CHECKSUM = sha256(BYTES).hexdigest()
LIMITS = Limits(4, 1024, 20, 60)


def connect():
    return connect_side('vps')


def envelope(kind, payload, sequence):
    return {'schema_version': '1.0.0', 'message_id': str(uuid.uuid4()),
            'kind': kind, 'subject': 'iaia-transfer', 'audience': 'vps-transfer',
            'stream': 'iaia-events', 'sequence': sequence, 'payload_digest': digest(payload),
            'payload': payload}


def catalog_event(sequence):
    catalog_path = Path(__file__).resolve().parents[1] / 'catalog' / 'synthetic.json'
    catalog = json.loads(catalog_path.read_text())['payload']
    catalog['contest_id'] = 'private-test-' + uuid.uuid4().hex
    return envelope('catalog_revision', catalog, sequence)


def catalog_delivery(message, *, signed=True):
    raw = canonical(message)
    signed_headers = headers(raw, 'deliver')
    if not signed:
        signed_headers['X-Transfer-Signature'] = '0' * 64
    scope = {'type': 'http', 'method': 'POST', 'headers': [
        (key.lower().encode('ascii'), value.encode('ascii')) for key, value in signed_headers.items()
    ]}

    async def body():
        return {'type': 'http.request', 'body': raw, 'more_body': False}

    return asyncio.run(transfer(Request(scope, body)))


class PrivateAuthorityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('DATABASE_DSN') != (
            'host=dentro-rebuild-b11-vpsquota20261117-vps-db-1 port=5432 dbname=dentro_vps user=dentro_vps_app'
        ):
            raise RuntimeError('The isolated private authority PostgreSQL instance is required')
        with connect() as connection:
            version = connection.execute("SELECT current_setting('server_version_num')::integer").fetchone()[0]
            if not 160000 <= version < 170000:
                raise RuntimeError('PostgreSQL 16 is required')

    def _account(self):
        login = 'private_' + uuid.uuid4().hex[:16]
        password = secrets.token_urlsafe(24)
        with connect() as connection:
            owner = store.create_account(connection, login, password, 'Private fixture')
        token, csrf, _ = store.login_password(connect, login, password, None)
        return owner, token, csrf

    def _upload(self, account, object_id='file', generation=1, stage=True):
        with connect() as connection:
            reservation = reserve(connection, *account[1:], uuid.uuid4(),
                                  Work('upload', object_id, generation, 100), LIMITS)
            intent = authority.open_upload(connection, *account[1:], reservation.handle, uuid.uuid4())
        if stage:
            ingest = self._stage(intent)
            self._enqueue(account, reservation.handle)
            return intent, ingest, reservation.handle
        return intent, None, reservation.handle

    def _stage(self, intent):
        with connect() as connection:
            return authority.record_staged(connection, intent.ref, intent.command_id, CHECKSUM, len(BYTES))

    def _enqueue(self, account, handle):
        with connect() as connection:
            return authority.queue_private_ingest(connection, *account[1:], handle)

    def _next_sequence(self):
        with connect() as connection:
            row = connection.execute("SELECT cursor FROM dentro_app_transfer_lane WHERE stream='iaia-events'").fetchone()
        return 1 if row is None else row[0] + 1

    def _message(self, intent, ingest, sequence=None, **changes):
        payload = {**ingest, 'command_id': str(intent.command_id)}
        del payload['request_id']
        payload.update(changes)
        return envelope('private_ready', payload, self._next_sequence() if sequence is None else sequence)

    def _publish(self, message, **kwargs):
        with connect() as connection:
            return authority.receive_ready(connection, message, CONTEXT, now=NOW, **kwargs)

    def _use(self, ref, method='download'):
        with connect() as connection:
            authority.authorize_use(connection, ref, method)

    def test_upload_quarantine_is_owner_scoped_and_requires_exact_metadata(self):
        account = self._account()
        other = self._account()
        intent, _, handle = self._upload(account, stage=False)
        self.assertEqual(intent.ref.owner_id, account[0])
        with connect() as connection:
            self.assertEqual(authority.open_upload(connection, *account[1:], handle, intent.command_id), intent)
            with self.assertRaises(store.Denied):
                authority.open_upload(connection, *other[1:], handle, intent.command_id)
            with self.assertRaises(store.Conflict):
                authority.record_staged(connection, intent.ref, intent.command_id, CHECKSUM, 101)
        self._use(intent.ref, 'upload')
        for method in ('download', 'citation', 'query'):
            with self.assertRaises(store.Denied):
                self._use(intent.ref, method)
        ingest = self._stage(intent)
        self.assertEqual(self._stage(intent), ingest)
        check(ingest, SCHEMAS['private_ingest'])
        with connect() as connection:
            with self.assertRaises(store.Conflict):
                authority.record_staged(connection, intent.ref, intent.command_id, 'a' * 64, len(BYTES))
        self._use(intent.ref, 'finalize')
        with self.assertRaises(store.Denied):
            self._use(intent.ref, 'upload')
        with self.assertRaises(store.Denied):
            self._use(intent.ref)
        for changes in ({'content_digest': 'a' * 64}, {'byte_count': len(BYTES) + 1},
                        {'command_id': str(uuid.uuid4())}, {'generation': 2}):
            with self.assertRaises(ContractError):
                self._publish(self._message(intent, ingest, **changes))
        observed = self._message(intent, ingest)
        denied = self._publish(observed)
        self.assertEqual(denied['disposition'], 'denied')
        with connect() as connection:
            self.assertEqual(status(connection, account[1], handle).state, 'dispatched')
        self._enqueue(account, handle)
        self.assertEqual(self._publish(observed), denied)
        self.assertEqual(self._publish(self._message(intent, ingest))['disposition'], 'applied')
        self._use(intent.ref)
        with self.assertRaises(store.Denied):
            self._use(replace(intent.ref, owner_id=other[0]))

    def test_replacement_preserves_only_current_ready_and_denies_superseded_completions(self):
        account = self._account()
        original, ingest, _ = self._upload(account)
        self.assertEqual(self._publish(self._message(original, ingest))['disposition'], 'applied')
        superseded, old_ingest, _ = self._upload(account, generation=2)
        replacement, new_ingest, _ = self._upload(account, generation=3)
        self._use(original.ref)
        with self.assertRaises(store.Denied):
            self._use(superseded.ref, 'finalize')
        self.assertEqual(self._publish(self._message(superseded, old_ingest))['disposition'], 'denied')
        self.assertEqual(self._publish(self._message(replacement, new_ingest))['disposition'], 'applied')
        self.assertEqual(self._publish(self._message(original, ingest))['disposition'], 'denied')
        self._use(replacement.ref)
        with self.assertRaises(store.Denied):
            self._use(original.ref)

    def test_ready_rejects_tampered_envelope_digest_or_staged_record(self):
        account = self._account()
        intent, ingest, handle = self._upload(account)
        ready = self._message(intent, ingest)
        original = load_wire(self._enqueue(account, handle))
        changed_payload = {**original['payload'], 'request_id': str(uuid.uuid4())}
        changed = {**original, 'payload': changed_payload, 'payload_digest': digest(changed_payload)}
        with connect() as connection:
            connection.execute('''UPDATE public.dentro_app_command_outbox
                SET envelope=%s,envelope_digest=%s WHERE message_id=%s''',
                (canonical(changed), digest(changed), intent.command_id))
        with self.assertRaisesRegex(ContractError, 'differs from the committed ingest command'):
            self._publish(ready)
        with connect() as connection:
            connection.execute('''UPDATE public.dentro_app_command_outbox
                SET envelope=%s,envelope_digest=%s WHERE message_id=%s''',
                (canonical(original), '0' * 64, intent.command_id))
        with self.assertRaisesRegex(ContractError, 'differs from the committed ingest command'):
            self._publish(ready)
        with connect() as connection:
            connection.execute('''UPDATE public.dentro_app_command_outbox
                SET envelope_digest=%s WHERE message_id=%s''', (digest(original), intent.command_id))
            connection.execute('''UPDATE public.dentro_app_private_object
                SET byte_count=%s WHERE command_id=%s''', (len(BYTES) + 1, intent.command_id))
        changed_ready = self._message(intent, ingest, byte_count=len(BYTES) + 1)
        with self.assertRaisesRegex(ContractError, 'differs from the committed ingest command'):
            self._publish(changed_ready)
        self.assertEqual(self._next_sequence(), ready['sequence'])
        with connect() as connection:
            self.assertEqual(status(connection, account[1], handle).state, 'dispatched')
            connection.execute('''UPDATE public.dentro_app_private_object
                SET byte_count=%s WHERE command_id=%s''', (len(BYTES), intent.command_id))
        self.assertEqual(self._publish(ready)['disposition'], 'applied')

    def test_recorded_ready_receipt_replays_after_ingest_record_is_absent(self):
        account = self._account()
        intent, ingest, _ = self._upload(account)
        ready = self._message(intent, ingest)
        original = self._publish(ready)
        self.assertEqual(original['disposition'], 'applied')
        temporary_id = uuid.uuid4()
        with connect() as connection:
            connection.execute('''UPDATE public.dentro_app_command_outbox SET message_id=%s WHERE message_id=%s''',
                               (temporary_id, intent.command_id))
        try:
            self.assertEqual(self._publish(ready), original)
            self.assertEqual(self._next_sequence(), ready['sequence'] + 1)
        finally:
            with connect() as connection:
                connection.execute('''UPDATE public.dentro_app_command_outbox SET message_id=%s WHERE message_id=%s''',
                                   (intent.command_id, temporary_id))

    def test_same_digest_is_a_separate_owner_grant_and_profile_revision_does_not_revoke_it(self):
        owner, other = self._account(), self._account()
        first, first_ingest, _ = self._upload(owner)
        second, second_ingest, _ = self._upload(other)
        self.assertEqual(first_ingest['content_digest'], second_ingest['content_digest'])
        for intent, ingest in ((first, first_ingest), (second, second_ingest)):
            self.assertEqual(self._publish(self._message(intent, ingest))['disposition'], 'applied')
        with connect() as connection:
            store.save_profile(connection, *owner[1:], {
                'revision': 0, 'request_id': str(uuid.uuid4()), 'display_name': 'New name', 'profile_text': '',
                'preferences': {'scopes': [], 'states': [], 'careers': []},
            })
        self._use(first.ref)
        with connect() as connection:
            self.assertEqual(authority.revoke_authorization(connection, owner[0], 1), 2)
        for invalid in (first.ref, replace(first.ref, authorization_revision=2)):
            with self.assertRaises(store.Denied):
                self._use(invalid)
        self._use(second.ref)
        new, new_ingest, _ = self._upload(owner, generation=2)
        self.assertEqual(new.ref.authorization_revision, 2)
        self.assertEqual(self._publish(self._message(new, new_ingest))['disposition'], 'applied')
        self._use(new.ref)

    def test_lost_ack_replays_exact_receipt_through_normal_delivery_and_catalog_keeps_order(self):
        account = self._account()
        intent, ingest, handle = self._upload(account)
        ready = self._message(intent, ingest)
        with self.assertRaisesRegex(RuntimeError, 'Injected precommit failure'):
            self._publish(ready, fail_before_commit=True)
        self.assertEqual(self._next_sequence(), ready['sequence'])
        with connect() as connection:
            self.assertEqual(status(connection, account[1], handle).state, 'dispatched')
        with self.assertRaises(store.Denied):
            self._use(intent.ref)
        lost_ack = self._publish(ready)
        with connect() as connection:
            with self.assertRaises(ContractError):
                authority.receive_ready(connection, ready, {**CONTEXT, 'current_epoch': 3}, now=NOW)
        following = catalog_event(ready['sequence'] + 1)
        with connect() as connection:
            catalog_ack = receive(connection, following)
            self.assertEqual(receive(connection, following), catalog_ack)
        self.assertEqual(self._publish(ready), lost_ack)
        self.assertEqual(self._publish(self._message(intent, ingest))['disposition'], 'stale')
        with connect() as connection:
            self.assertEqual(status(connection, account[1], handle).retained_bytes, len(BYTES))
        changed = {**ready['payload'], 'byte_count': len(BYTES) + 1}
        with self.assertRaises(ContractError):
            self._publish({**ready, 'payload': changed, 'payload_digest': digest(changed)})
        self._use(intent.ref)

    def _contender(self, pids, action):
        with connect() as connection:
            connection.autocommit = True
            connection.execute("SET lock_timeout='6s'")
            connection.execute("SET statement_timeout='8s'")
            pids.put(connection.info.backend_pid)
            return action(connection)

    def _wait_for_lock(self, probe, pids, blocker):
        waiter = pids.get(timeout=5)
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            lock = probe.execute('SELECT %s=ANY(pg_blocking_pids(%s))', (blocker, waiter)).fetchone()[0]
            if lock:
                return waiter
            time.sleep(0.01)
        self.fail('Independent PostgreSQL session did not wait on the expected transaction')

    def test_revocation_commits_first_after_positive_precheck(self):
        account = self._account()
        intent, ingest, handle = self._upload(account)
        ready = self._message(intent, ingest)
        self._use(intent.ref, 'finalize')
        pids = Queue()
        with ThreadPoolExecutor(max_workers=1) as worker:
            with connect() as blocker, blocker.transaction():
                self.assertEqual(authority.revoke_authorization(blocker, account[0], 1), 2)
                completion = worker.submit(self._contender, pids,
                                           lambda db: authority.receive_ready(db, ready, CONTEXT, now=NOW))
                self._wait_for_lock(blocker, pids, blocker.info.backend_pid)
            self.assertEqual(completion.result(timeout=8)['disposition'], 'denied')
        with self.assertRaises(store.Denied):
            self._use(intent.ref)
        with connect() as connection:
            self.assertEqual(status(connection, account[1], handle).state, 'dispatched')

    def test_publication_commits_first_and_later_revocation_closes_use(self):
        account = self._account()
        intent, ingest, handle = self._upload(account)
        ready = self._message(intent, ingest)
        pids = Queue()
        with ThreadPoolExecutor(max_workers=2) as worker:
            with connect() as blocker, blocker.transaction():
                blocker.execute('''SELECT 1 FROM dentro_app_work_reservation
                    WHERE owner_id=%s AND handle=%s FOR UPDATE''', (account[0], handle))
                completion = worker.submit(self._contender, pids,
                                           lambda db: authority.receive_ready(db, ready, CONTEXT, now=NOW))
                publisher = self._wait_for_lock(blocker, pids, blocker.info.backend_pid)
                published = blocker.execute('''SELECT ready_message_id FROM dentro_app_private_object
                    WHERE owner_id=%s AND object_id=%s AND generation=%s''',
                    (account[0], intent.ref.object_id, intent.ref.generation)).fetchone()[0]
                self.assertIsNone(published)
                revoked = worker.submit(self._contender, pids,
                                        lambda db: authority.revoke_authorization(db, account[0], 1))
                self._wait_for_lock(blocker, pids, publisher)
            ack = completion.result(timeout=8)
            self.assertEqual(revoked.result(timeout=8), 2)
        self.assertEqual(ack['disposition'], 'applied')
        self.assertEqual(self._publish(ready), ack)
        with self.assertRaises(store.Denied):
            self._use(intent.ref)

    def test_gap_holds_private_use_through_reconciliation_and_status_cannot_publish(self):
        account = self._account()
        initial, initial_ingest, _ = self._upload(account)
        self.assertEqual(self._publish(self._message(initial, initial_ingest))['disposition'], 'applied')
        intent, ingest, _ = self._upload(account, generation=2)
        sequence = self._next_sequence()
        ahead = self._message(intent, ingest, sequence + 1)
        with self.assertRaises(SequenceGap):
            self._publish(ahead)
        with self.assertRaises(ContractError):
            self._publish(envelope('command_status', {
                'command_id': str(intent.command_id), 'state': 'complete', 'reason': 'none',
            }, sequence))
        self.assertEqual(self._next_sequence(), sequence)
        for ref in (initial.ref, intent.ref):
            with self.assertRaises(store.Denied):
                self._use(ref)
        with connect() as connection:
            self.assertEqual(receive(connection, catalog_event(sequence))['disposition'], 'applied')
        with self.assertRaises(store.Denied):
            self._use(initial.ref)
        self.assertEqual(self._publish(ahead)['disposition'], 'applied')
        self._use(intent.ref)

    def test_authenticated_catalog_gap_holds_existing_private_use_until_full_catchup(self):
        account = self._account()
        intent, ingest, _ = self._upload(account)
        self.assertEqual(self._publish(self._message(intent, ingest))['disposition'], 'applied')
        sequence = self._next_sequence()
        ahead = catalog_event(sequence + 1)
        with tempfile.TemporaryDirectory() as directory:
            credential = Path(directory) / 'credential'
            credential.write_text(json.dumps({'epoch': 1, 'key': secrets.token_hex(32)}))
            credential.chmod(0o600)
            with patch.dict(os.environ, {'TRANSFER_TOKEN_FILE': str(credential)}):
                self.assertEqual(catalog_delivery(ahead, signed=False).status_code, 409)
                self._use(intent.ref)
                self.assertEqual(catalog_delivery(ahead).status_code, 409)
                with self.assertRaises(store.Denied):
                    self._use(intent.ref)
                self.assertEqual(self._next_sequence(), sequence)
                self.assertEqual(catalog_delivery(catalog_event(sequence)).status_code, 200)
                with self.assertRaises(store.Denied):
                    self._use(intent.ref)
                self.assertEqual(catalog_delivery(ahead).status_code, 200)
                self._use(intent.ref)
                current = catalog_event(self._next_sequence())
                skipped = envelope('catalog_revision', {**current['payload'], 'revision': 2}, current['sequence'])
                self.assertEqual(catalog_delivery(skipped).status_code, 409)
                with self.assertRaises(store.Denied):
                    self._use(intent.ref)
                self.assertEqual(catalog_delivery(current).status_code, 200)
        self._use(intent.ref)

    def test_ambient_transactions_cannot_claim_an_ack_or_drop_a_gap_hold(self):
        account = self._account()
        intent, ingest, _ = self._upload(account)
        sequence = self._next_sequence()
        with connect() as connection, connection.transaction(force_rollback=True):
            for operation in (lambda: receive(connection, catalog_event(sequence + 1)),
                              lambda: authority.receive_ready(connection, self._message(intent, ingest, sequence),
                                                                 CONTEXT, now=NOW)):
                with self.assertRaisesRegex(ValueError, 'requires an idle connection'):
                    operation()
        self.assertEqual(self._next_sequence(), sequence)
        self.assertEqual(self._publish(self._message(intent, ingest))['disposition'], 'applied')


if __name__ == '__main__':
    unittest.main()
