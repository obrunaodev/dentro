"""Call the verified database interface without exposing privileged SQL to runtime callers."""
from dataclasses import asdict
import json


def restricted_writer(db):
    """Use the restricted interface only for an explicitly provisioned non-owner role."""
    row = db.execute('''SELECT r.rolsuper OR n.nspowner=r.oid AS owner,
        CASE WHEN to_regprocedure('observation_storage_write(bigint,jsonb,jsonb,text)') IS NULL THEN false
        ELSE has_function_privilege(current_user,'observation_storage_write(bigint,jsonb,jsonb,text)','EXECUTE') END AS permitted
        FROM pg_roles r JOIN pg_namespace n ON n.nspname=current_schema() WHERE r.rolname=current_user''').fetchone()
    return not row['owner'] and row['permitted']


def write_packet(prepared):
    """Serialize already-verified immutable codec output; include no validation or source-approval claims."""
    from .observation_storage import PreparedStorage, _SEAL
    if not isinstance(prepared, PreparedStorage) or prepared.seal is not _SEAL:
        raise ValueError('A verified prepared storage record is required')
    c = prepared.content
    return {'raw': prepared.original_text, 'template': prepared.template_text, 'policy_id': c.policy_id,
            'snapshot_id': c.snapshot_id, 'slots': [asdict(slot) for slot in c.slots],
            'blobs': {blob.blob_sha256: blob.literal.decode('utf-8') for blob in c.blobs}}


def _token_packet(expected):
    return {key: getattr(expected, key) for key in ('observation_id','run_id','source_id','checked_at','source_status',
                                                  'binding','original_sha256','original_bytes')}


def _raise_boundary(exc):
    message = str(exc).splitlines()[0]
    code = message.partition(':')[0]
    if getattr(exc, 'sqlstate', None) == 'P0001' and code.startswith('storage_'):
        from .observation_storage import StorageContention, StorageCodecError
        if code == 'storage_contention':
            raise StorageContention(message) from exc
        raise StorageCodecError(code, message) from exc
    raise exc


def fence_restricted(db, expected):
    """Retain the original storage read fence without granting callers arbitrary UPDATE rights."""
    from .observation_storage import _connection, _token
    _connection(db, writing=True)
    _token(expected)
    try:
        db.execute('SELECT observation_storage_fence(?::jsonb)', (json.dumps(_token_packet(expected)),))
    except Exception as exc:
        _raise_boundary(exc)


def write_restricted(db, prepared, run_id, expected=None, reverse_owner=None):
    """Keep the verified storage mutation in the caller transaction and preserve its original fence."""
    from .observation_storage import StoredObservation
    token = None if expected is None else _token_packet(expected)
    try:
        row = db.execute('SELECT * FROM observation_storage_write(?,?::jsonb,?::jsonb,?)',
            (run_id, json.dumps(write_packet(prepared), ensure_ascii=False, allow_nan=False),
             None if token is None else json.dumps(token, ensure_ascii=False), reverse_owner)).fetchone()
    except Exception as exc:
        # Preserve the existing worker retry vocabulary across the SQL boundary.
        _raise_boundary(exc)
    return StoredObservation(row['observation_id'], row['storage_version'], row['storage_generation'])
