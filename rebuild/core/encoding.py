"""Canonical JSON bytes and SHA-256 identity shared by every layer."""
import hashlib
import json


def canonical(value):
    """Serialize provenance deterministically without nonfinite JSON values."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def digest(raw):
    """Identify exact source bytes by SHA-256."""
    if not isinstance(raw, bytes):
        raise ValueError('Bytes required')
    return hashlib.sha256(raw).hexdigest()
