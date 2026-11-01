"""Bound indexed publication JSON before PostgreSQL parses its derived index values."""
import json

MAX_RECORD_BYTES = 32 * 1024 * 1024


def encode_source_record(record):
    """Reject oversized metadata explicitly instead of hitting PostgreSQL JSONB size limits."""
    if not isinstance(record, dict):
        raise ValueError('Invalid source record')
    encoded = json.dumps(record, ensure_ascii=False, allow_nan=False)
    if len(encoded.encode()) > MAX_RECORD_BYTES:
        raise ValueError('Publication metadata exceeds 32 MiB after authority deduplication')
    return encoded
