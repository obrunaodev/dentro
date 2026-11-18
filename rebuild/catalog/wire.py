#!/usr/bin/env python3
"""Runtime wire validation adapted from the frozen A2.2 v1 contract; no evaluator state."""
import hashlib
import json
import re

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
    elif kind == "null":
        valid = value is None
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
    except (ValueError, RecursionError) as exc:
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
