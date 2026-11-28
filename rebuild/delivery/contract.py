"""Dentro canonical JSON v1 and the bounded contract grammar every signed lane validates with."""
import hashlib
import json
import re

MAX_INTEGER = 2**53 - 1
MAX_WIRE_BYTES = 65536
ID = ("str", 1, 96, r"[a-zA-Z0-9][a-zA-Z0-9_.:-]*")
UUID = ("str", 36, 36, r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
DIGEST = ("str", 64, 64, r"[0-9a-f]{64}")
REV = ("int", 1, MAX_INTEGER)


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
