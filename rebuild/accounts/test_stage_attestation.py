"""Exercise stage attestation over real private HTTP and both PostgreSQL authorities."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import secrets
import socket
from threading import Event
import time
import uuid

from rebuild.delivery.contract import ContractError, canonical, load_wire

from rebuild.accounts import private_authority as authority, stage_attestation as attest, store, upload_capability as upload
from rebuild.accounts import test_upload_capability as f41, test_upload_quarantine as f42, test_upload_staging as f43
from rebuild.accounts.security import token_digest
from rebuild.accounts.upload_staging import INITIAL_GRACE_SECONDS
from rebuild.accounts.work_quota import Work, reserve


def _resign(raw, changes, credential, domain):
    claims = {**load_wire(raw)['claims'], **changes}
    return canonical({'claims': claims, 'signature': upload._sign(credential[1], domain, claims)})


class StageAttestationTests(f43.DurableUploadStageTests):
    def setUp(self):
        super().setUp()
        self.now = 1000
        self.challenge_credential, self.proof_credential = (1, secrets.token_bytes(32)), (2, secrets.token_bytes(32))
        self.load_challenge, self.load_proof = lambda: self.challenge_credential, lambda: self.proof_credential
        self.clock = lambda: self.now
        self.calls, self.exchanges = [], []
        self.before_reply = lambda _, proof: proof
        self.iaia = self.enterContext(f41.serve(self._iaia))

    def _iaia(self, method, path, raw):
        self.calls.append((method, path))
        proof = attest.iaia_attest(method, path, raw, f43.connect_iaia,
                                  self.load_challenge, self.load_proof, clock=self.clock)
        self.exchanges.append((raw, proof))
        return self.before_reply(raw, proof)

    def _prepare(self, owner=0, *, object_id=None, stage=True):
        account = self.accounts[owner]
        object_id = object_id if object_id is not None else 'attest-' + uuid.uuid4().hex
        command_id = uuid.uuid4()
        with f42.connect() as connection:
            hold = reserve(connection, *account[1:], uuid.uuid4(), Work('upload', object_id, 1, 1024), f43.LIMITS)
        cap = upload.issue_upload(f42.connect, *account[1:], hold.handle, command_id, lambda: self.origin_key)
        raw = self.body if owner == 0 else self.changed
        if stage:
            f43._send(self._gateway(), cap, raw)
        return cap, hold.handle, command_id, raw

    def _attest(self, handle, owner=0, port=None):
        return attest.attest_upload(f42.connect, *self.accounts[owner][1:], handle,
                                    self.iaia.server_port if port is None else port,
                                    self.load_challenge, self.load_proof, clock=self.clock)

    def _metadata(self, cap):
        with f42.connect() as connection:
            return connection.execute(f'''SELECT p.content_digest,p.byte_count,p.ready_message_id,q.state
                FROM public.dentro_app_private_object p JOIN public.dentro_app_work_reservation q
                  ON (q.owner_id,q.dispatch_id)=(p.owner_id,p.command_id)
                WHERE p.owner_id=%s AND p.object_id=%s AND p.generation=%s AND p.authorization_revision=%s''',
                f43._ref(cap)).fetchone()

    def _queue_state(self):
        with f42.connect() as connection:
            vps = (connection.execute('SELECT count(*) FROM dentro_app_transfer_inbox').fetchone(),
                   connection.execute('SELECT * FROM dentro_app_transfer_lane ORDER BY stream').fetchall())
        with f43.connect_iaia() as connection:
            return vps, connection.execute('SELECT count(*) FROM dentro_iaia_transfer_outbox').fetchone()

    def _owner_lock_available(self, raw, proof):
        owner = load_wire(raw)['claims']['ref']['owner_id']
        with f42.connect() as connection:
            found = connection.execute('SELECT 1 FROM dentro_app_account WHERE owner_id=%s FOR UPDATE NOWAIT',
                                       (owner,)).fetchone()
        self.assertIsNotNone(found)
        return proof

    def _assert_exchange(self, record, exchange, owner):
        cap, handle, command_id, body = record
        request, proof = exchange
        request_claims = load_wire(request)['claims']
        proof_claims = load_wire(proof)['claims']
        self.assertEqual(request_claims['ref'], {key: cap['claims'][key] for key in attest.REF})
        self.assertEqual(proof_claims['ref'], request_claims['ref'])
        self.assertEqual(request_claims['command_id'], str(command_id))
        self.assertEqual(proof_claims['command_id'], str(command_id))
        self.assertEqual(proof_claims['challenge_digest'], sha256(request).hexdigest())
        self.assertEqual((proof_claims['nonce'], proof_claims['content_digest'], proof_claims['byte_count']),
                         (request_claims['nonce'], sha256(body).hexdigest(), len(body)))
        row = self._row(cap)
        for sensitive in (*self.accounts[owner][1:], str(handle), row[0], row[1],
                          self.challenge_credential[1].hex(), self.proof_credential[1].hex()):
            self.assertNotIn(sensitive.encode(), request)
            self.assertNotIn(sensitive.encode(), proof)
        self.assertEqual(set(request_claims), set(attest.CHALLENGE))
        self.assertEqual(set(proof_claims), set(attest.PROOF))

    def test_scoped_attestation_is_idempotent_and_neither_publishes_nor_locks_over_http(self):
        object_id = 'same-attested-' + uuid.uuid4().hex
        records = [self._prepare(owner, object_id=object_id) for owner in range(2)]
        pending = [self._row(record[0]) for record in records]
        queues = self._queue_state()
        self.before_reply = self._owner_lock_available
        for owner, record in enumerate(records):
            cap, handle, _, body = record
            self.assertEqual(self._metadata(cap), (None, None, None, 'dispatched'))
            expected = {'state': 'quarantine_verified', 'byte_count': len(body)}
            self.assertEqual(self._attest(handle, owner), expected)
            self._assert_exchange(record, self.exchanges[-1], owner)
            self.assertEqual(self._attest(handle, owner), expected)
            self.assertEqual(self._metadata(cap), (sha256(body).hexdigest(), len(body), None, 'dispatched'))
            own, name, generation, revision = f43._ref(cap)
            with f42.connect() as connection, self.assertRaises(store.Denied):
                authority.authorize_use(connection, authority.ObjectRef(uuid.UUID(own), name, generation, revision), 'download')
        self.assertEqual([self._row(record[0]) for record in records], pending)
        self.assertEqual(self._queue_state(), queues)
        self.before_reply = lambda _, proof: _resign(proof, {'content_digest': '0' * 64}, self.proof_credential,
                                                     attest.PROOF_DOMAIN)
        with self.assertRaises(store.Conflict):
            self._attest(records[0][1])
        self.assertEqual(self._metadata(records[0][0]), (sha256(self.body).hexdigest(), len(self.body), None, 'dispatched'))
        nonces = [load_wire(request)['claims']['nonce'] for request, _ in self.exchanges]
        self.assertEqual(len(nonces), len(set(nonces)))

    def test_attests_retry_verified_bytes_without_disclosing_the_lease(self):
        record = self._prepare(stage=False)
        cap, handle, _, body = record
        cut, _ = self._launch(cap, body, 'before-put')
        self._exit(cut, expected=41)
        with f43.connect_iaia() as connection:
            connection.execute(f'''UPDATE {f43.TABLE} SET claimed_at=clock_timestamp()-make_interval(secs=>%s)
                WHERE {f43.REF}''', (INITIAL_GRACE_SECONDS + 1, *f43._ref(cap)))
        self.assertEqual(f43._send(self._gateway(), cap, body), {'state': 'quarantined', 'byte_count': len(body)})
        with f43.connect_iaia() as connection:
            lease = connection.execute(f'SELECT retry_id FROM {f43.TABLE} WHERE {f43.REF}', f43._ref(cap)).fetchone()[0]
        self.assertIsNotNone(lease)
        self.assertEqual(self._attest(handle), {'state': 'quarantine_verified', 'byte_count': len(body)})
        self._assert_exchange(record, self.exchanges[-1], 0)
        for raw in self.exchanges[-1]:
            self.assertNotIn(str(lease).encode(), raw)
        self.assertEqual(self._metadata(cap), (sha256(body).hexdigest(), len(body), None, 'dispatched'))

    def test_no_challenge_for_foreign_handle_bad_csrf_or_undispatched_reservation(self):
        cap, handle, _, _ = self._prepare(stage=False)
        with self.assertRaises(store.Denied):
            self._attest(handle, owner=1)
        token, csrf = self.accounts[0][1:]
        for invalid in (None, secrets.token_hex(32)):
            with self.assertRaises(store.Denied):
                attest.attest_upload(f42.connect, token, invalid, handle, self.iaia.server_port,
                                     self.load_challenge, self.load_proof, clock=self.clock)
        with f42.connect() as connection:
            hold = reserve(connection, token, csrf, uuid.uuid4(),
                           Work('upload', 'not-dispatched-' + uuid.uuid4().hex, 1, 1024), f43.LIMITS)
        with self.assertRaises(store.Denied):
            self._attest(hold.handle)
        self.proof_credential = self.challenge_credential
        with self.assertRaises(store.Denied):
            self._attest(handle)
        self.assertEqual(self.calls, [])
        self._assert_vps_pending(cap)

    def test_iaia_does_not_sign_absent_or_pending_quarantine_rows(self):
        cap, handle, _, _ = self._prepare(stage=False)
        with self.assertRaises(store.Denied):
            self._attest(handle)
        cut, _ = self._launch(cap, self.body, 'before-put')
        self._exit(cut, expected=41)
        self.assertEqual(self._row(cap)[4], 'pending')
        with self.assertRaises(store.Denied):
            self._attest(handle)
        self.assertEqual(self.exchanges, [])
        self._assert_vps_pending(cap)

    def test_iaia_rejects_wrong_path_purpose_method_epoch_and_extra_fields(self):
        cap, handle, _, _ = self._prepare()
        with f42.connect() as connection:
            intent = authority.pending_upload(connection, *self.accounts[0][1:], handle)
        raw = attest._challenge(intent, self.challenge_credential, self.now)
        for path, method in ((attest.PATH + '/', 'POST'), (attest.PATH + '?q=1', 'POST'), (attest.PATH, 'GET')):
            self.assertEqual(f41.call(self.iaia.server_port, path, raw, method), (403, b''))
        for changes in ({'method': 'GET'}, {'path': '/elsewhere'}, {'schema_version': '2.0.0'},
                        {'purpose': 'download'}, {'audience': attest.VPS_AUDIENCE}, {'bucket': 'injected'}):
            altered = _resign(raw, changes, self.challenge_credential, attest.CHALLENGE_DOMAIN)
            self.assertEqual(f41.call(self.iaia.server_port, attest.PATH, altered), (400, b''))
        old_epoch = _resign(raw, {'credential_epoch': 99}, self.challenge_credential, attest.CHALLENGE_DOMAIN)
        wrong_key = _resign(raw, {}, self.service_key, attest.CHALLENGE_DOMAIN)
        for invalid in (old_epoch, wrong_key):
            self.assertEqual(f41.call(self.iaia.server_port, attest.PATH, invalid), (403, b''))
        duplicate = raw.replace(b'"claims":{', b'"claims":{"purpose":"download",', 1)
        self.assertEqual(f41.call(self.iaia.server_port, attest.PATH, duplicate), (400, b''))
        self.now += upload.REQUEST_LIFETIME
        self.assertEqual(f41.call(self.iaia.server_port, attest.PATH, raw), (403, b''))
        self.assertEqual(self.exchanges, [])
        self._assert_vps_pending(cap)

    def test_vps_rejects_resigned_cross_scope_nonce_command_digest_and_epoch(self):
        cap, handle, _, _ = self._prepare()
        ref = {key: cap['claims'][key] for key in attest.REF}
        for changed in ({'ref': {**ref, 'owner_id': str(self.accounts[1][0])}}, {'ref': {**ref, 'generation': 2}},
                        {'command_id': str(uuid.uuid4())}, {'nonce': str(uuid.uuid4())}, {'challenge_digest': '1' * 64},
                        {'expires_at': self.now + upload.REQUEST_LIFETIME - 1}, {'credential_epoch': 1}):
            with self.subTest(field=next(iter(changed))):
                self.before_reply = lambda _, proof: _resign(proof, changed, self.proof_credential, attest.PROOF_DOMAIN)
                with self.assertRaises(store.Denied):
                    self._attest(handle)
        self.before_reply = lambda _, proof: _resign(proof, {'disposition': 'ready'}, self.proof_credential, attest.PROOF_DOMAIN)
        with self.assertRaises(ContractError):
            self._attest(handle)
        self.before_reply = lambda _, proof: _resign(proof, {'byte_count': 1025}, self.proof_credential, attest.PROOF_DOMAIN)
        with self.assertRaises(store.Conflict):
            self._attest(handle)
        self._assert_vps_pending(cap)

    def test_partition_and_lost_response_leave_no_staged_metadata_and_replay_fails(self):
        cap, handle, _, body = self._prepare()
        with socket.socket() as port:
            port.bind(('127.0.0.1', 0))
            with self.assertRaises(upload.AuthorityUnavailable):
                self._attest(handle, port=port.getsockname()[1])
        self._assert_vps_pending(cap)
        self.before_reply = lambda _, __: None
        with self.assertRaises(upload.AuthorityUnavailable):
            self._attest(handle)
        self._assert_vps_pending(cap)
        _, lost = self.exchanges[-1]
        self.before_reply = lambda _, __: lost
        with self.assertRaises(store.Denied):
            self._attest(handle)
        self._assert_vps_pending(cap)
        self.before_reply = lambda _, proof: proof
        self.assertEqual(self._attest(handle), {'state': 'quarantine_verified', 'byte_count': len(body)})
        self.assertEqual(self._metadata(cap), (sha256(body).hexdigest(), len(body), None, 'dispatched'))

    def _wait_for_vps_owner_block(self, blocker):
        with f42.connect() as observer:
            observer.autocommit = True
            until = time.monotonic() + 1.3
            while time.monotonic() < until:
                waiting = observer.execute('SELECT EXISTS (SELECT 1 FROM pg_stat_activity '
                                           'WHERE %s=ANY(pg_blocking_pids(pid)))',
                                           (blocker.info.backend_pid,)).fetchone()[0]
                if waiting:
                    return
                time.sleep(0.01)
        self.fail('The attestation apply did not wait on the real VPS owner row')

    def _denied_after_owner_wait(self, mutate):
        cap, handle, _, _ = self._prepare()
        ready, reply = Event(), Event()

        def wait_for_lock(_, proof):
            ready.set()
            if not reply.wait(2):
                raise upload.AuthorityUnavailable
            return proof

        self.before_reply = wait_for_lock
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self._attest, handle)
            self.assertTrue(ready.wait(2))
            with f42.connect() as blocker:
                blocker.execute('SELECT owner_id FROM dentro_app_account WHERE owner_id=%s FOR UPDATE',
                                (self.accounts[0][0],)).fetchone()
                reply.set()
                self._wait_for_vps_owner_block(blocker)
                mutate(blocker, cap)
            with self.assertRaises(store.Denied):
                result.result(timeout=3)
        self._assert_vps_pending(cap)

    def test_waiting_attestation_rechecks_owner_revision(self):
        self._denied_after_owner_wait(lambda connection, cap: authority.revoke_authorization(
            connection, self.accounts[0][0], cap['claims']['authorization_revision']))

    def test_waiting_attestation_rechecks_challenge_expiry_and_credential_epoch(self):
        for change in ('expiry', 'proof epoch', 'challenge epoch'):
            with self.subTest(change=change):
                def mutate(_, __):
                    if change == 'expiry':
                        self.now += upload.REQUEST_LIFETIME
                    elif change == 'proof epoch':
                        self.proof_credential = (self.proof_credential[0] + 1, secrets.token_bytes(32))
                    else:
                        self.challenge_credential = (self.challenge_credential[0] + 1, secrets.token_bytes(32))
                self._denied_after_owner_wait(mutate)

    def test_waiting_attestation_rechecks_session_expiry(self):
        # Use a fresh session so this regression cannot invalidate another fixture test's credentials.
        accounts = list(self.accounts)
        del self.scopes[str(accounts[0][0])]
        accounts[0] = f42.UploadQuarantineTests._account()
        self.accounts = accounts
        self.scopes[str(accounts[0][0])] = (self.buckets[0], self.credentials[0])
        self._denied_after_owner_wait(lambda connection, _: connection.execute('''
            UPDATE dentro_app_account_session SET expires_at=clock_timestamp() WHERE token_digest=%s''',
            (token_digest(accounts[0][1]),)))
