#!/usr/bin/env python3
"""Validate A2.2 v1 envelopes and evaluate isolated delivery/erasure transitions."""
import argparse
import copy
import hashlib
import json
import re
import sys
import uuid

VERSION = "1.0.0"
MAX_INTEGER = 2**53 - 1
MAX_WIRE_BYTES = 65536
ID = ("str", 1, 96, r"[a-zA-Z0-9][a-zA-Z0-9_.:-]*")
UUID = ("str", 36, 36, r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
DIGEST = ("str", 64, 64, r"[0-9a-f]{64}")
REV = ("int", 1, MAX_INTEGER)
OWNER = {"owner_id": ID, "authorization_revision": REV}
OBJECT = {**OWNER, "object_id": ID, "generation": REV, "content_digest": DIGEST,
          "byte_count": ("int", 1, 26214400)}
STORES = ("bytes", "passages", "indexes", "caches", "temporary", "jobs")
SCHEMAS = {
    "refresh": {"request_id": UUID, "scope_id": ID},
    "private_ingest": {**OBJECT, "request_id": UUID},
    "owner_revoke": OWNER,
    "owner_erase": {**OWNER, "deletion_revision": REV},
    "protection_grant": {**OWNER, "grant_id": ID, "evidence_id": ID,
                         "grant_revision": REV, "selection_sequence": REV},
    "protection_revoke": {**OWNER, "grant_id": ID, "grant_revision": REV},
    "selection_fence": {"contest_id": ID, "through_selection_sequence": REV},
    "catalog_revision": {
        "contest_id": ID, "revision": REV,
        "state": ("enum", "current", "withdrawn"),
        "reason": ("enum", "verified", "amendment_unresolved", "correction", "retired"),
        "source_checked_at": ("int", 0, MAX_INTEGER),
        "facts": ("list", 0, 32, {"fact_id": ID, "value": ("str", 1, 512, r"[^\x00-\x1f\x7f\ud800-\udfff]*"),
                                  "evidence_id": ID}),
        "evidence": ("list", 1, 32, {"evidence_id": ID, "document_digest": DIGEST,
                                      "page": ("int", 1, 100000)})},
    "private_ready": {**OBJECT, "command_id": UUID},
    "private_erased": {**OWNER, "deletion_revision": REV, "command_id": UUID,
                       "erased_stores": ("list", 6, 6, ("enum", *STORES))},
    "command_status": {"command_id": UUID, "state": ("enum", "queued", "running", "failed", "complete"),
                       "reason": ("enum", "none", "budget", "source_unavailable", "revoked")},
}
COMMANDS = frozenset({"refresh", "private_ingest", "owner_revoke", "owner_erase",
                      "protection_grant", "protection_revoke", "selection_fence"})
ENVELOPE = {"schema_version": ("enum", VERSION), "message_id": UUID, "kind": ("enum", *SCHEMAS),
            "subject": ("enum", "vps-transfer", "iaia-transfer"),
            "audience": ("enum", "vps-transfer", "iaia-transfer"),
            "stream": ("enum", "vps-commands", "iaia-events"), "sequence": REV,
            "payload_digest": DIGEST}
ACK = {"schema_version": ("enum", VERSION), "receipt_id": UUID, "message_id": UUID,
       "receiver": ("enum", "vps-transfer", "iaia-transfer"),
       "stream": ("enum", "vps-commands", "iaia-events"), "sequence": REV,
       "envelope_digest": DIGEST, "durable_commit_id": UUID,
       "disposition": ("enum", "applied", "stale", "denied")}


class ContractError(ValueError):
    """Represent an input rejection without acknowledging delivery."""


def canonical(value):
    """Encode validated values with Dentro canonical JSON v1 (ASCII, sorted keys)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(value):
    """Return the lowercase SHA-256 of canonical JSON, not of file bytes."""
    return hashlib.sha256(canonical(value)).hexdigest()


def check(value, rule, path="root"):
    """Validate exact object keys, bounded primitives and bounded collections."""
    if isinstance(rule, dict):
        if type(value) is not dict or set(value) != set(rule):
            raise ContractError(f"{path}: exact object keys required")
        for key, child in rule.items():
            check(value[key], child, f"{path}.{key}")
        return
    kind, *limits = rule
    valid = False
    if kind == "int":
        valid = type(value) is int and limits[0] <= value <= limits[1]
    elif kind == "str":
        valid = (type(value) is str and limits[0] <= len(value) <= limits[1]
                 and re.fullmatch(limits[2], value) is not None)
    elif kind == "enum":
        valid = type(value) is str and value in limits
    elif kind == "list":
        valid = type(value) is list and limits[0] <= len(value) <= limits[1]
        if valid:
            for index, child in enumerate(value):
                check(child, limits[2], f"{path}[{index}]")
    if not valid:
        raise ContractError(f"{path}: invalid {kind}")


def load_wire(raw):
    """Parse one bounded UTF-8 JSON object, rejecting duplicate keys and constants."""
    if type(raw) is not bytes or len(raw) > MAX_WIRE_BYTES:
        raise ContractError("wire: bytes required, at most 65536 bytes")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ContractError("wire: duplicate object key")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ContractError("wire: non-finite number")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                          parse_constant=invalid_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ContractError("wire: invalid JSON") from exc


def validate_envelope(message):
    """Validate v1 wire shape, route, digest and compact public provenance."""
    if (type(message) is not dict or type(message.get("kind")) is not str
            or message["kind"] not in SCHEMAS):
        raise ContractError("envelope: unknown kind")
    check(message, {**ENVELOPE, "payload": SCHEMAS[message["kind"]]})
    if len(canonical(message)) > MAX_WIRE_BYTES:
        raise ContractError("envelope: too large")
    command = message["kind"] in COMMANDS
    route = ("vps-transfer", "iaia-transfer", "vps-commands") if command else (
        "iaia-transfer", "vps-transfer", "iaia-events")
    if tuple(message[key] for key in ("subject", "audience", "stream")) != route:
        raise ContractError("envelope: invalid route")
    payload = message["payload"]
    if digest(payload) != message["payload_digest"]:
        raise ContractError("envelope: payload digest mismatch")
    if message["kind"] == "catalog_revision":
        evidence = [item["evidence_id"] for item in payload["evidence"]]
        facts = [item["fact_id"] for item in payload["facts"]]
        if len(evidence) != len(set(evidence)) or len(facts) != len(set(facts)):
            raise ContractError("catalog: repeated fact/evidence identity")
        if any(item["evidence_id"] not in evidence for item in payload["facts"]):
            raise ContractError("catalog: unresolved evidence pointer")
        if payload["state"] == "withdrawn" and payload["facts"]:
            raise ContractError("catalog: withdrawn facts must be empty")
    if message["kind"] == "private_erased" and set(payload["erased_stores"]) != set(STORES):
        raise ContractError("erasure: every store required once")
    return message


def authorize(message, context, now, method="deliver"):
    """Check trusted transport claims supplied after external credential verification."""
    check(context, {"service": ID, "audience": ID, "method": ("enum", method),
                    "stream": ID, "kinds": ("list", 1, len(SCHEMAS), ("enum", *SCHEMAS)),
                    "issued_at": ("int", 0, MAX_INTEGER), "expires_at": REV,
                    "credential_epoch": REV, "current_epoch": REV})
    if type(now) is not int or now < 0:
        raise ContractError("authorization: invalid clock")
    if (context["service"] != message["subject"] or context["audience"] != message["audience"]
            or context["stream"] != message["stream"] or message["kind"] not in context["kinds"]
            or not context["issued_at"] <= now < context["expires_at"]
            or context["expires_at"] - context["issued_at"] > 300
            or context["credential_epoch"] != context["current_epoch"]):
        raise ContractError("authorization: denied")


def validate_ack(receipt, original, context, now=100):
    """Bind an authenticated durable receipt to exactly one sender outbox record."""
    validate_envelope(original)
    check(receipt, ACK)
    expected = {"message_id": original["message_id"], "receiver": original["audience"],
                "stream": original["stream"], "sequence": original["sequence"],
                "envelope_digest": digest(original)}
    if any(receipt[key] != value for key, value in expected.items()):
        raise ContractError("ack: mismatched outbox record")
    reverse = {**original, "subject": original["audience"], "audience": original["subject"]}
    authorize(reverse, context, now, method="ack")
    return receipt


class ReferenceInbox:
    """Evaluate one receiver's atomic durable transitions in memory, without I/O."""

    def __init__(self, receiver):
        if receiver not in ("vps-transfer", "iaia-transfer"):
            raise ContractError("receiver: unknown service")
        self.receiver = receiver
        self.state = {"cursor": 0, "receipts": {}, "sequences": {}, "jobs": {},
                      "catalog": {}, "revisions": {}, "owners": {}, "objects": {},
                      "grants": {}, "fences": {}, "deletions": {}, "erasure_commands": {},
                      "outgoing": {}, "statuses": {}, "intents": {}, "object_intents": {}}
        self.blocked_through = 0
        self.recovery_ready = True
        self.required_marker_digest = None

    def receive(self, message, context, now=100, fail_before_commit=False):
        """Commit receipt, cursor and effect together; replay returns the original ACK."""
        validate_envelope(message)
        authorize(message, context, now)
        if message["audience"] != self.receiver or not self.recovery_ready:
            raise ContractError("receiver: wrong audience or recovery not reconciled")
        fingerprint = digest(message)
        existing = self.state["receipts"].get(message["message_id"])
        if existing:
            if existing["envelope_digest"] != fingerprint:
                raise ContractError("delivery: conflicting message ID reuse")
            return copy.deepcopy(existing)
        sequence = message["sequence"]
        if sequence != self.state["cursor"] + 1:
            if sequence > self.state["cursor"] + 1:
                self.blocked_through = max(sequence, self.blocked_through)
            raise ContractError("delivery: gap or conflicting sequence reuse")
        staged = copy.deepcopy(self.state)
        disposition = self._apply(staged, message)
        receipt = {"schema_version": VERSION, "receipt_id": str(uuid.uuid4()),
                   "message_id": message["message_id"], "receiver": self.receiver,
                   "stream": message["stream"], "sequence": sequence,
                   "envelope_digest": fingerprint, "durable_commit_id": str(uuid.uuid4()),
                   "disposition": disposition}
        staged["receipts"][message["message_id"]] = receipt
        staged["sequences"][sequence] = message["message_id"]
        staged["cursor"] = sequence
        if fail_before_commit:
            raise ContractError("injected: rollback before commit")
        self.state = staged
        if sequence >= self.blocked_through:
            self.blocked_through = 0
        return copy.deepcopy(receipt)

    def _apply(self, state, message):
        kind, payload = message["kind"], message["payload"]
        if kind == "catalog_revision":
            return self._catalog(state, payload)
        if kind in ("owner_revoke", "owner_erase"):
            return self._revoke(state, message)
        if kind == "private_erased":
            return self._private_event(state, message)
        if "owner_id" in payload:
            owner = state["owners"].get(payload["owner_id"], {"revision": 1, "deleted": False})
            if owner["deleted"] or payload["authorization_revision"] != owner["revision"]:
                return "denied"
        if kind in ("private_ingest", "refresh"):
            return self._request(state, message)
        if kind == "private_ready":
            return self._private_event(state, message)
        elif kind == "protection_grant":
            return self._grant(state, payload, True)
        elif kind == "protection_revoke":
            return self._grant(state, payload, False)
        elif kind == "selection_fence":
            contest = payload["contest_id"]
            state["fences"][contest] = max(state["fences"].get(contest, 0), payload["through_selection_sequence"])
        elif kind == "command_status":
            if payload["command_id"] not in state["outgoing"]:
                raise ContractError("status: unknown command")
            state["statuses"][payload["command_id"]] = copy.deepcopy(payload)
        return "applied"

    def _request(self, state, message):
        kind, payload = message["kind"], message["payload"]
        intent = state["intents"].get(payload["request_id"])
        identity = digest({"kind": kind, "payload": payload})
        if intent and intent != identity:
            raise ContractError("intent: conflicting request ID reuse")
        if intent:
            return "stale"
        if kind == "private_ingest":
            key = (payload["owner_id"], payload["object_id"], payload["generation"])
            old = state["objects"].get(key)
            if old and old["payload"] != payload:
                raise ContractError("private ingest: conflicting object generation")
            if old:
                return "stale"
            state["objects"][key] = {
                "stores": {"temporary", "jobs"}, "ready": False, "payload": copy.deepcopy(payload)}
        state["intents"][payload["request_id"]] = identity
        state["jobs"][message["message_id"]] = copy.deepcopy(payload)
        return "applied"

    def _catalog(self, state, payload):
        contest, revision = payload["contest_id"], payload["revision"]
        key = (contest, revision)
        prior = state["revisions"].get(key)
        if prior and prior != digest(payload):
            raise ContractError("catalog: conflicting entity revision reuse")
        current = state["catalog"].get(contest, {"revision": 0})["revision"]
        if revision <= current:
            return "stale"
        if revision != current + 1:
            raise ContractError("catalog: entity revision gap")
        state["revisions"][key] = digest(payload)
        state["catalog"][contest] = copy.deepcopy(payload)
        return "applied"

    def _revoke(self, state, message):
        payload, kind = message["payload"], message["kind"]
        owner = payload["owner_id"]
        old = state["owners"].get(owner, {"revision": 1, "deleted": False})
        if old["deleted"]:
            if kind == "owner_revoke":
                return "stale"
            if (state["deletions"][owner] != payload["deletion_revision"]
                    or old["revision"] != payload["authorization_revision"]):
                raise ContractError("erasure: immutable owner tombstone")
            return "stale"
        if payload["authorization_revision"] < old["revision"]:
            return "stale"
        if kind == "owner_revoke" and payload["authorization_revision"] == old["revision"]:
            return "stale"
        state["owners"][owner] = {"revision": payload["authorization_revision"],
                                   "deleted": old["deleted"] or kind == "owner_erase"}
        state["grants"] = {key: value for key, value in state["grants"].items() if key[0] != owner}
        if kind == "owner_erase":
            old_deletion = state["deletions"].get(owner, 0)
            if old_deletion and old_deletion != payload["deletion_revision"]:
                raise ContractError("erasure: deletion identity cannot change")
            state["deletions"][owner] = payload["deletion_revision"]
            state["erasure_commands"][owner] = message["message_id"]
        return "applied"

    def _grant(self, state, payload, active):
        key = (payload["owner_id"], payload["grant_id"])
        old = state["grants"].get(key)
        value = {"revision": payload["grant_revision"], "active": active, "payload": copy.deepcopy(payload)}
        if old and old["revision"] == value["revision"] and old != value:
            raise ContractError("grant: conflicting revision")
        if old and old["revision"] >= value["revision"]:
            return "stale"
        state["grants"][key] = value
        return "applied"

    def _private_event(self, state, message):
        payload, kind = message["payload"], message["kind"]
        owner = payload["owner_id"]
        if kind == "private_erased":
            if (state["deletions"].get(owner) != payload["deletion_revision"]
                    or state["erasure_commands"].get(owner) != payload["command_id"]
                    or state["owners"][owner]["revision"] != payload["authorization_revision"]):
                raise ContractError("erasure: unmatched receipt")
            state["owners"][owner]["erasure_complete"] = True
            return "applied"
        expected = state["jobs"].get(payload["command_id"])
        if not expected or any(expected[key] != payload[key] for key in OBJECT):
            raise ContractError("private ready: unmatched authorized intent")
        state["objects"][(owner, payload["object_id"], payload["generation"])] = {
            "ready": True, "stores": set(), "payload": copy.deepcopy(payload)}
        return "applied"

    def authorize_upload(self, command):
        """Record a VPS authorized intent before its command enters the outbox."""
        validate_envelope(command)
        if (self.receiver != "vps-transfer" or command["kind"] != "private_ingest"
                or not self.recovery_ready):
            raise ContractError("intent: VPS private ingest required")
        payload = command["payload"]
        owner = self.state["owners"].get(payload["owner_id"], {"revision": 1, "deleted": False})
        if owner["deleted"] or owner["revision"] != payload["authorization_revision"]:
            raise ContractError("intent: revoked")
        key = (payload["owner_id"], payload["object_id"], payload["generation"])
        prior = self.state["object_intents"].get(key)
        if prior and prior != payload:
            raise ContractError("intent: conflicting object generation")
        existing = self.state["outgoing"].get(command["message_id"])
        if existing and existing != command:
            raise ContractError("intent: conflicting command ID reuse")
        self.state["object_intents"][key] = copy.deepcopy(payload)
        self.state["jobs"][command["message_id"]] = copy.deepcopy(payload)
        self.state["outgoing"][command["message_id"]] = copy.deepcopy(command)

    def revoke_locally(self, command):
        """Record VPS revocation/deletion and its command atomically in the model."""
        validate_envelope(command)
        if self.receiver != "vps-transfer" or command["kind"] not in ("owner_revoke", "owner_erase"):
            raise ContractError("revocation: VPS command required")
        existing = self.state["outgoing"].get(command["message_id"])
        if existing and existing != command:
            raise ContractError("revocation: conflicting command ID reuse")
        staged = copy.deepcopy(self.state)
        self._revoke(staged, command)
        staged["outgoing"][command["message_id"]] = copy.deepcopy(command)
        self.state = staged

    def finish_private(self, owner, object_id, generation, authorization_revision, authority):
        """Fence late local processing with current VPS authorization at commit time."""
        check({"owner_id": owner, "object_id": object_id, "generation": generation,
               "authorization_revision": authorization_revision},
              {**OWNER, "object_id": ID, "generation": REV})
        check(authority, {**OWNER, "state": ("enum", "active", "revoked", "unavailable")})
        authorization = self.state["owners"].get(owner, {"revision": 1, "deleted": False})
        key = (owner, object_id, generation)
        if (self.receiver != "iaia-transfer" or not self.recovery_ready
                or authority != {"owner_id": owner, "authorization_revision": authorization_revision, "state": "active"}
                or authorization["deleted"] or authorization["revision"] != authorization_revision
                or key not in self.state["objects"]):
            raise ContractError("private commit: unavailable or revoked")
        record = self.state["objects"][key]
        if record["payload"]["authorization_revision"] != authorization_revision:
            raise ContractError("private commit: stale job")
        record.update(ready=True, stores=set(STORES))

    def erase_store(self, owner, store):
        """Idempotently remove one owner's derivations from one simulated store."""
        check(owner, ID)
        check(store, ("enum", *STORES))
        if self.receiver != "iaia-transfer" or owner not in self.state["deletions"]:
            raise ContractError("erasure: durable deletion intent required")
        for key, value in self.state["objects"].items():
            if key[0] == owner:
                value["stores"].discard(store)
                value["ready"] = False
        self.state["objects"] = {key: value for key, value in self.state["objects"].items()
                                  if key[0] != owner or value["stores"]}
        if store == "jobs":
            self.state["jobs"] = {key: value for key, value in self.state["jobs"].items()
                                  if value.get("owner_id") != owner}

    def erasure_payload(self, owner):
        """Produce completion only after all six stores are empty for this owner."""
        check(owner, ID)
        if (owner not in self.state["deletions"] or self.receiver != "iaia-transfer"
                or any(key[0] == owner and value["stores"] for key, value in self.state["objects"].items())
                or any(value.get("owner_id") == owner for value in self.state["jobs"].values())):
            raise ContractError("erasure: incomplete")
        return {"owner_id": owner, "authorization_revision": self.state["owners"][owner]["revision"],
                "deletion_revision": self.state["deletions"][owner],
                "command_id": self.state["erasure_commands"][owner], "erased_stores": list(STORES)}

    def restore(self, snapshot, required_marker_digest):
        """Load a trusted local checkpoint while keeping serving and delivery closed."""
        if type(snapshot) is not dict or set(snapshot) != set(self.state):
            raise ContractError("restore: trusted reference checkpoint required")
        check(required_marker_digest, DIGEST)
        self.state = copy.deepcopy(snapshot)
        self.required_marker_digest = required_marker_digest
        self.recovery_ready = False

    def reconcile_deletions(self, markers):
        """Apply an authoritative complete marker set before opening a restored model."""
        if (self.recovery_ready or type(markers) is not list
                or digest(markers) != self.required_marker_digest):
            raise ContractError("restore: authoritative marker checkpoint required")
        staged = copy.deepcopy(self.state)
        for command in markers:
            validate_envelope(command)
            if command["kind"] != "owner_erase":
                raise ContractError("restore: erase markers required")
            self._revoke(staged, command)
        self.state = staged
        self.recovery_ready = True


def main():
    """Validate a bounded JSON envelope file without contacting either host."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("envelope")
    args = parser.parse_args()
    try:
        with open(args.envelope, "rb") as source:
            message = load_wire(source.read(MAX_WIRE_BYTES + 1))
        validate_envelope(message)
    except (OSError, ContractError, TypeError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(f"PASS: Dentro transfer {VERSION}; {message['kind']}; payload and route valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
