"""Preserve the repository's Python JSON equivalence independently of raw storage identity."""
import hashlib
import json

CANONICAL_POLICY = 'python-json-sort-v1'


def semantic_fingerprint(payload):
    """Hash the exact canonical JSON convention historically used by observation listings."""
    if not isinstance(payload, dict):
        raise ValueError('An observation object is required')
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(b'dentro:observation-listing:v1\0' + canonical).hexdigest()
