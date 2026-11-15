"""Bound indexed publication JSON before PostgreSQL parses its derived index values."""
import json
import hashlib
from dataclasses import dataclass

from .observation_content import StorageCodecError, UnresolvedObservation
from .observation_storage import PreparedStorage, prepare_storage

MAX_RECORD_BYTES = 32 * 1024 * 1024
_DERIVED = {'assessment', 'documents', 'document_errors', 'document_deferred', 'linked_document_batch',
            'discovery_cursor', 'discovery_pages_deferred', 'bank_discoveries', 'document_inventory',
            'exam_availability', 'answer_key_availability', 'retained_pending', 'pending_retry_urls',
            'text_normalization', 'discovery_fingerprint'}


@dataclass(frozen=True)
class PreparedSourceObservation:
    """Keep the original source record and its prepared storage together before transaction locks."""
    record: dict
    storage: PreparedStorage
    enriched: bool


def encode_source_record(record):
    """Reject oversized metadata explicitly instead of hitting PostgreSQL JSONB size limits."""
    if not isinstance(record, dict):
        raise ValueError('Invalid source record')
    encoded = json.dumps(record, ensure_ascii=False, allow_nan=False)
    if len(encoded.encode()) > MAX_RECORD_BYTES:
        raise ValueError('Publication metadata exceeds 32 MiB after authority deduplication')
    return encoded


def prepare_encoded_observation(raw):
    """Prepare existing serialized observation bytes without changing producer-specific encoding limits."""
    if not isinstance(raw, (str, bytes)):
        raise ValueError('Encoded observation must be text or bytes')
    storage = prepare_storage(raw)
    if isinstance(storage, UnresolvedObservation):
        raise StorageCodecError(storage.code, storage.reason)
    return storage


def prepare_source_observations(observations):
    """Prepare lossless storage and existing discovery deduplication semantics outside locks."""
    if not isinstance(observations, list) or any(not isinstance(item, dict) for item in observations):
        raise ValueError('Source observations must be objects in a list')
    prepared = []
    for item in observations:
        metadata = {key: value for key, value in item.items() if key not in _DERIVED}
        fingerprint = hashlib.sha256(json.dumps(metadata, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        record = {**item, 'discovery_fingerprint': fingerprint}
        storage = prepare_encoded_observation(encode_source_record(record))
        # Presence is meaningful for cleared progress/error fields; empty documents
        # and our own stored fingerprint alone still represent repeated metadata.
        enriched = bool(item.get('documents')) or any(key in item for key in
            _DERIVED - {'assessment', 'text_normalization', 'documents', 'discovery_fingerprint'})
        prepared.append(PreparedSourceObservation(record, storage, enriched))
    return prepared
