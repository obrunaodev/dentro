"""Synthetic A2.2 regressions; no network, database, storage or application imports."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from transfer_contract import (ACK, COMMANDS, ContractError, ReferenceInbox, SCHEMAS,
                               STORES, VERSION, canonical, check, digest, load_wire,
                               validate_ack, validate_envelope)

FIXTURE = json.loads(Path(__file__).with_name("fixtures.json").read_text())


def envelope(kind, sequence=1, number=None, **overrides):
    """Build deterministic wire envelopes from the versioned synthetic payloads."""
    command = kind in COMMANDS
    payload = copy.deepcopy(FIXTURE["payloads"][kind])
    payload.update(overrides)
    return {"schema_version": VERSION,
            "message_id": f"00000000-0000-4000-8000-{(number or sequence):012d}",
            "kind": kind, "subject": "vps-transfer" if command else "iaia-transfer",
            "audience": "iaia-transfer" if command else "vps-transfer",
            "stream": "vps-commands" if command else "iaia-events", "sequence": sequence,
            "payload_digest": digest(payload), "payload": payload}


def context(message, **overrides):
    """Simulate claims already verified at the receiving transport boundary."""
    result = {"service": message["subject"], "audience": message["audience"],
              "stream": message["stream"], "method": "deliver", "kinds": [message["kind"]],
              "issued_at": 90, "expires_at": 200, "credential_epoch": 1, "current_epoch": 1}
    result.update(overrides)
    return result


def deliver(inbox, message, **options):
    """Deliver a fixture through normal validation and authorization."""
    return inbox.receive(message, context(message), **options)


class WireTests(unittest.TestCase):
    def test_every_frozen_family_validates(self):
        self.assertEqual(set(FIXTURE["payloads"]), set(SCHEMAS))
        for kind in SCHEMAS:
            with self.subTest(kind=kind):
                validate_envelope(envelope(kind))

    def test_canonical_digest_vector(self):
        self.assertEqual(canonical({"b": "São", "a": 1}), b'{"a":1,"b":"S\\u00e3o"}')
        self.assertEqual(digest({"b": "São", "a": 1}), FIXTURE["canonical_digest"])

    def test_wire_rejects_duplicate_keys_nonfinite_oversize_bad_utf8(self):
        for raw in (b'{"kind":"refresh","kind":"owner_erase"}', b'{"x":NaN}',
                    b" " * 65537, b'"\xff"', b"[" * 2000):
            with self.subTest(raw=raw[:30]), self.assertRaises(ContractError):
                load_wire(raw)

    def test_unknown_fields_versions_types_bounds_and_tamper(self):
        for key, value in (("schema_version", "1.0.1"), ("schema_version", "2.0.0"),
                           ("sequence", True), ("sequence", 2**53), ("subject", "iaia-transfer"),
                           ("extra", "secret"), ("payload_digest", "0" * 64)):
            message = envelope("refresh")
            message[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ContractError):
                validate_envelope(message)
        for changes in ({"byte_count": 26214401}, {"filename": "secret.pdf"}, {"owner_id": "../ana"}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate_envelope(envelope("private_ingest", **changes))

    def test_malformed_kind_is_a_boundary_rejection(self):
        for kind in (None, True, 1, [], {}, ["refresh"]):
            with self.subTest(kind=kind), self.assertRaises(ContractError):
                validate_envelope({"kind": kind})

    def test_catalog_requires_evidence_and_withdrawn_has_no_current_values(self):
        for changes in ({"evidence": []}, {"state": "withdrawn"},
                        {"facts": [{"fact_id": "deadline", "value": "2026", "evidence_id": "missing"}]},
                        {"facts": [{"fact_id": "name", "value": "bad\nbody", "evidence_id": "ev-1"}]}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate_envelope(envelope("catalog_revision", **changes))
        with self.assertRaises(ContractError):
            validate_envelope(envelope("catalog_revision", facts=[
                {"fact_id": "name", "value": "\ud800", "evidence_id": "ev-1"}]))
        validate_envelope(envelope("catalog_revision", facts=[
            {"fact_id": "name", "value": "São João — inscrições", "evidence_id": "ev-1"}]))

    def test_cli_accepts_fixture_rejects_invalid_without_services(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "envelope.json"
            for value, code, expected in ((envelope("refresh"), 0, "PASS: Dentro transfer 1.0.0; refresh; payload and route valid"),
                                           ({}, 1, "FAIL: envelope: unknown kind")):
                path.write_bytes(canonical(value))
                result = subprocess.run([sys.executable, str(Path(__file__).with_name("transfer_contract.py")), str(path)],
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, code)
                self.assertEqual((result.stdout + result.stderr).strip(), expected)


class DeliveryTests(unittest.TestCase):
    def test_lost_ack_replay_stable_receipt_one_job(self):
        inbox = ReferenceInbox("iaia-transfer")
        message = envelope("refresh")
        first = deliver(inbox, message)
        check(first, ACK)
        self.assertEqual(first, deliver(inbox, message))
        self.assertEqual(inbox.state["cursor"], 1)
        self.assertEqual(len(inbox.state["jobs"]), 1)
        self.assertEqual(first["envelope_digest"], digest(message))


    def test_sender_requires_authenticated_matching_durable_ack(self):
        message = envelope("refresh")
        receipt = deliver(ReferenceInbox("iaia-transfer"), message)
        claims = context(message, service="iaia-transfer", audience="vps-transfer", method="ack")
        self.assertEqual(validate_ack(receipt, message, claims), receipt)
        for key, value in (("envelope_digest", "f" * 64), ("sequence", 2),
                           ("receiver", "vps-transfer"), ("stream", "iaia-events")):
            with self.subTest(key=key), self.assertRaises(ContractError):
                validate_ack({**receipt, key: value}, message, claims)
        with self.assertRaises(ContractError):
            validate_ack(receipt, message, {**claims, "current_epoch": 2})

    def test_rollback_leaves_no_receipt_cursor_or_effect_then_retry(self):
        inbox = ReferenceInbox("iaia-transfer")
        old = copy.deepcopy(inbox.state)
        with self.assertRaisesRegex(ContractError, "rollback"):
            deliver(inbox, envelope("refresh"), fail_before_commit=True)
        self.assertEqual(old, inbox.state)
        self.assertEqual(deliver(inbox, envelope("refresh"))["disposition"], "applied")

    def test_full_envelope_identity_and_sequence_conflict(self):
        inbox = ReferenceInbox("iaia-transfer")
        deliver(inbox, envelope("refresh"))
        before = copy.deepcopy(inbox.state)
        for message in (envelope("refresh", 2, number=1), envelope("refresh", 1, number=2),
                        envelope("refresh", 1, scope_id="other")):
            with self.assertRaises(ContractError):
                deliver(inbox, message)
            self.assertEqual(inbox.state, before)

    def test_gap_never_acks_skips_or_mutates_durable_state(self):
        inbox = ReferenceInbox("iaia-transfer")
        old = copy.deepcopy(inbox.state)
        with self.assertRaisesRegex(ContractError, "gap"):
            deliver(inbox, envelope("refresh", 2))
        self.assertEqual(old, inbox.state)
        self.assertEqual(inbox.blocked_through, 2)
        deliver(inbox, envelope("refresh", 1))
        self.assertEqual(inbox.blocked_through, 2)
        deliver(inbox, envelope("refresh", 2))
        self.assertEqual(inbox.blocked_through, 0)
        self.assertEqual(len(inbox.state["jobs"]), 1)

    def test_untrusted_claims_never_create_a_receipt_even_for_duplicate(self):
        inbox = ReferenceInbox("iaia-transfer")
        message = envelope("refresh")
        deliver(inbox, message)
        before = copy.deepcopy(inbox.state)
        for claims in ({"service": "iaia-transfer"}, {"audience": "vps-transfer"},
                       {"kinds": ["owner_erase"]}, {"stream": "iaia-events"},
                       {"expires_at": 100}, {"issued_at": 101}, {"expires_at": 500},
                       {"credential_epoch": 1, "current_epoch": 2}):
            with self.subTest(claims=claims), self.assertRaises(ContractError):
                inbox.receive(message, context(message, **claims))
            self.assertEqual(before, inbox.state)

    def test_withdrawal_stale_new_event_and_entity_revision_conflict(self):
        inbox = ReferenceInbox("vps-transfer")
        deliver(inbox, envelope("catalog_revision"))
        deliver(inbox, envelope("catalog_revision", 2, revision=2, state="withdrawn",
                                reason="amendment_unresolved", facts=[]))
        stale = deliver(inbox, envelope("catalog_revision", 3, revision=1))
        self.assertEqual(stale["disposition"], "stale")
        self.assertEqual(inbox.state["catalog"]["contest-1"]["facts"], [])
        before = copy.deepcopy(inbox.state)
        for changes in ({"revision": 1, "reason": "correction"}, {"revision": 4}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                deliver(inbox, envelope("catalog_revision", 4, **changes))
            self.assertEqual(before, inbox.state)


    def test_vps_authorized_generation_cannot_be_overwritten(self):
        inbox = ReferenceInbox("vps-transfer")
        original = envelope("private_ingest")
        inbox.authorize_upload(original)
        before = copy.deepcopy(inbox.state)
        changed = envelope("private_ingest", 2, content_digest="f" * 64,
                           request_id="00000000-0000-4000-8000-000000000099")
        with self.assertRaisesRegex(ContractError, "generation"):
            inbox.authorize_upload(changed)
        self.assertEqual(before, inbox.state)
        self.assertEqual(deliver(inbox, envelope("private_ready"))["disposition"], "applied")
        record = inbox.state["objects"][("ana", "upload-1", 1)]
        self.assertEqual(record["payload"]["content_digest"], "a" * 64)
        before = copy.deepcopy(inbox.state)
        with self.assertRaises(ContractError):
            deliver(inbox, envelope("private_ready", 2, content_digest="f" * 64))
        self.assertEqual(before, inbox.state)

    def test_request_and_object_generation_identity(self):
        inbox = ReferenceInbox("iaia-transfer")
        command = envelope("private_ingest")
        deliver(inbox, command)
        inbox.finish_private("ana", "upload-1", 1, 1, FIXTURE["active_authority"])
        before_objects = copy.deepcopy(inbox.state["objects"])
        self.assertEqual(deliver(inbox, envelope("private_ingest", 2))["disposition"], "stale")
        self.assertEqual(inbox.state["objects"], before_objects)
        self.assertEqual(len(inbox.state["jobs"]), 1)
        for changes in ({"content_digest": "f" * 64},
                        {"request_id": "00000000-0000-4000-8000-000000000099"}):
            old = copy.deepcopy(inbox.state)
            with self.assertRaises(ContractError):
                deliver(inbox, envelope("private_ingest", 3, **changes))
            self.assertEqual(old, inbox.state)


class ErasureTests(unittest.TestCase):
    def setUp(self):
        self.iaia = ReferenceInbox("iaia-transfer")
        self.vps = ReferenceInbox("vps-transfer")
        self.ingest = envelope("private_ingest")
        self.erase = envelope("owner_erase", 3)
        self.vps.authorize_upload(self.ingest)
        deliver(self.iaia, self.ingest)
        self.iaia.finish_private("ana", "upload-1", 1, 1, FIXTURE["active_authority"])
        other = envelope("private_ingest", 2, owner_id="bruno", object_id="upload-2",
                         request_id="00000000-0000-4000-8000-000000000098")
        deliver(self.iaia, other)
        self.iaia.finish_private("bruno", "upload-2", 1, 1,
                                 {"owner_id": "bruno", "authorization_revision": 1, "state": "active"})
        self.vps.revoke_locally(self.erase)

    def test_partition_late_work_and_result_are_denied_before_remote_marker(self):
        for authority in ({"owner_id": "ana", "authorization_revision": 1, "state": "unavailable"},
                          {"owner_id": "ana", "authorization_revision": 2, "state": "revoked"},
                          {"owner_id": "bruno", "authorization_revision": 1, "state": "active"}):
            with self.subTest(authority=authority), self.assertRaises(ContractError):
                self.iaia.finish_private("ana", "upload-1", 1, 1, authority)
        self.assertEqual(deliver(self.vps, envelope("private_ready"))["disposition"], "denied")
        self.assertNotIn(("ana", "upload-1", 1), self.vps.state["objects"])
        with self.assertRaises(ContractError):
            self.vps.authorize_upload(envelope("private_ingest", 4))

    def test_interrupted_erasure_replay_all_stores_receipt_owner_isolation(self):
        bruno_before = copy.deepcopy(self.iaia.state["objects"][("bruno", "upload-2", 1)])
        deliver(self.iaia, self.erase)
        self.iaia.erase_store("ana", "bytes")
        with self.assertRaisesRegex(ContractError, "incomplete"):
            self.iaia.erasure_payload("ana")
        deliver(self.iaia, self.erase)
        for store in STORES:
            self.iaia.erase_store("ana", store)
        payload = self.iaia.erasure_payload("ana")
        message = envelope("private_erased", **payload)
        self.assertEqual(deliver(self.vps, message)["disposition"], "applied")
        self.assertTrue(self.vps.state["owners"]["ana"]["erasure_complete"])
        self.assertEqual(bruno_before, self.iaia.state["objects"][("bruno", "upload-2", 1)])
        self.assertFalse(any(key[0] == "ana" for key in self.iaia.state["objects"]))
        self.assertFalse(any(value.get("owner_id") == "ana" for value in self.iaia.state["jobs"].values()))
        self.assertEqual(deliver(self.iaia, envelope("private_ingest", 4))["disposition"], "denied")

    def test_semantic_delete_retry_preserves_original_command_and_tombstone(self):
        deliver(self.iaia, self.erase)
        self.assertEqual(deliver(self.iaia, envelope("owner_erase", 4))["disposition"], "stale")
        self.assertEqual(self.iaia.state["erasure_commands"]["ana"], self.erase["message_id"])
        old = copy.deepcopy(self.iaia.state)
        with self.assertRaisesRegex(ContractError, "immutable"):
            deliver(self.iaia, envelope("owner_erase", 5, deletion_revision=2))
        self.assertEqual(old, self.iaia.state)

    def test_receipt_is_not_completion_until_exact_deletion_command_matches(self):
        deliver(self.iaia, self.erase)
        self.assertNotIn("erasure_complete", self.vps.state["owners"]["ana"])
        for changes in ({"erased_stores": list(STORES)[:-1]}, {"deletion_revision": 9},
                        {"authorization_revision": 3}, {"command_id": self.ingest["message_id"]}):
            old = copy.deepcopy(self.vps.state)
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                deliver(self.vps, envelope("private_erased", **changes))
            self.assertEqual(old, self.vps.state)

    def test_restore_requires_exact_current_marker_checkpoint_before_traffic(self):
        backup = copy.deepcopy(self.iaia.state)
        restored = ReferenceInbox("iaia-transfer")
        restored.restore(backup, digest([self.erase]))
        with self.assertRaises(ContractError):
            restored.finish_private("ana", "upload-1", 1, 1, FIXTURE["active_authority"])
        with self.assertRaises(ContractError):
            deliver(restored, self.erase)
        with self.assertRaises(ContractError):
            restored.reconcile_deletions([])
        self.assertFalse(restored.recovery_ready)
        restored.reconcile_deletions([self.erase])
        self.assertTrue(restored.state["owners"]["ana"]["deleted"])
        with self.assertRaises(ContractError):
            restored.finish_private("ana", "upload-1", 1, 1, FIXTURE["active_authority"])
        self.assertEqual(deliver(restored, self.erase)["disposition"], "stale")
        self.assertEqual(restored.state["cursor"], 3)
        self.assertIn(("bruno", "upload-2", 1), restored.state["objects"])

    def test_restored_vps_cannot_authorize_upload_before_tombstone_replay(self):
        backup = copy.deepcopy(self.vps.state)
        restored = ReferenceInbox("vps-transfer")
        restored.restore(backup, digest([self.erase]))
        other = envelope("private_ingest", 4, owner_id="bruno", object_id="upload-2",
                         request_id="00000000-0000-4000-8000-000000000098")
        before = copy.deepcopy(restored.state)
        with self.assertRaises(ContractError):
            restored.authorize_upload(other)
        self.assertEqual(before, restored.state)
        restored.reconcile_deletions([self.erase])
        with self.assertRaises(ContractError):
            restored.authorize_upload(self.ingest)
        restored.authorize_upload(other)
        self.assertIn(other["message_id"], restored.state["outgoing"])

    def test_revoked_owner_cannot_regrant_and_erase_others(self):
        deliver(self.iaia, self.erase)
        self.assertEqual(deliver(self.iaia, envelope("protection_grant", 4))["disposition"], "denied")
        before = copy.deepcopy(self.iaia.state)
        with self.assertRaises(ContractError):
            self.iaia.erase_store("bruno", "bytes")
        self.assertEqual(before, self.iaia.state)


if __name__ == "__main__":
    unittest.main(verbosity=2)
