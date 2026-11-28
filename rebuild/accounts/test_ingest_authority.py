"""Verify exact live VPS ingest decisions over loopback and real PostgreSQL."""
import secrets
import unittest
from uuid import uuid4

from rebuild.catalog.database import connect
from rebuild.delivery.contract import digest, load_wire

from rebuild.accounts import ingest_authority as gate, private_authority as authority
from rebuild.accounts import test_private_ingest_outbox as fixture
from rebuild.accounts.account_erasure import request_account_erasure
from rebuild.accounts.store import Denied
from rebuild.accounts.test_upload_capability import serve
from rebuild.accounts.upload_capability import AuthorityUnavailable


class IngestAuthorityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.PrivateIngestOutboxTests.setUpClass()

    def setUp(self):
        self.now = 100
        self.challenge, self.decision = (1, secrets.token_bytes(32)), (1, secrets.token_bytes(32))
        self.loads = (lambda: self.challenge, lambda: self.decision)
        self.clock = lambda: self.now
        self.fixture = fixture.PrivateIngestOutboxTests()
        self.replace = lambda proof: proof
        self.server = self.enterContext(serve(self._vps))

    def _vps(self, method, path, raw):
        return self.replace(gate.vps_ingest_decision(method, path, raw, lambda: connect('vps'), *self.loads,
                                                     clock=self.clock))

    def _command(self, account):
        handle, _ = self.fixture.upload(account)
        return load_wire(self.fixture.enqueue(account, handle))

    def _observe(self, message):
        return gate.request_ingest_decision(message, self.server.server_port, *self.loads, clock=self.clock)

    def _verify(self, message, pair):
        return gate.verify_ingest_decision(message, pair, *self.loads, clock=self.clock)

    def test_exact_observation_is_signed_and_bound_to_its_challenge(self):
        message = self._command(self.fixture.account())
        first = self._observe(message)
        self.assertEqual(self._verify(message, first), 'authorized')
        self.assertEqual(load_wire(first[1])['claims']['envelope_digest'], digest(message))
        self.replace = lambda proof: first[1]
        with self.assertRaises(Denied):
            self._verify(message, self._observe(message))
        self.now += 10
        with self.assertRaises(Denied):
            self._verify(message, first)

    def test_live_owner_revocation_erasure_and_supersession_are_signed_denials(self):
        for invalidation in ('revision', 'erasure', 'generation'):
            with self.subTest(invalidation=invalidation):
                account = self.fixture.account()
                message = self._command(account)
                if invalidation == 'generation':
                    self.fixture.upload(account, generation=2, staged=False)
                else:
                    with connect('vps') as connection:
                        if invalidation == 'revision':
                            authority.revoke_authorization(connection, account[0], 1)
                        else:
                            request_account_erasure(connection, *account[1:], uuid4())
                self.assertEqual(self._verify(message, self._observe(message)), 'denied')

    def test_unknown_command_and_changed_exact_tuple_do_not_receive_a_decision(self):
        account, other = self.fixture.account(), self.fixture.account()
        message = self._command(account)
        changed = {**message['payload'], 'owner_id': str(other[0])}
        for changed_message in ({**message, 'message_id': str(uuid4())},
                                {**message, 'sequence': message['sequence'] + 1},
                                {**message, 'payload': changed, 'payload_digest': digest(changed)}):
            with self.assertRaises(AuthorityUnavailable):
                self._observe(changed_message)
        self.assertEqual(self._verify(message, self._observe(message)), 'authorized')

    def test_rotated_decision_credential_invalidates_in_flight_response(self):
        message = self._command(self.fixture.account())
        proof = self._observe(message)
        self.decision = (2, secrets.token_bytes(32))
        with self.assertRaises(Denied):
            self._verify(message, proof)
        self.assertEqual(self._verify(message, self._observe(message)), 'authorized')
