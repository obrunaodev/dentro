"""Validate and lock the shared storage boundaries used by ingestion stages."""
import hashlib
import json
from contextlib import contextmanager


def encode(value):
    """Encode bounded external or persisted payloads deterministically."""
    if not isinstance(value, dict):
        raise ValueError('Ingestion payload must be an object')
    result = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    if len(result.encode()) > 1048576:
        raise ValueError('Ingestion payload exceeds 1 MiB')
    return result


def identity(value):
    """Hash a validated identity payload without depending on dictionary order."""
    return hashlib.sha256(encode(value).encode()).hexdigest()


def identifier(value):
    """Reject missing or unbounded persistence identifiers at public boundaries."""
    if not isinstance(value, str) or not value.strip() or len(value) > 240:
        raise ValueError('Invalid ingestion identifier')
    return value


@contextmanager
def transaction(repo):
    """Serialize SQLite test writes while using PostgreSQL row locks in production."""
    with repo.connection() as db:
        if not hasattr(db, 'raw'):
            db.execute('BEGIN IMMEDIATE')
        yield db


def locked_row(db, table, key, value):
    """Lock an existing internal table row with parameterized identity values."""
    allowed = {'ingestion_resource_state': 'resource_key', 'contest_resources': 'id',
               'contest_workspaces': 'id', 'ingestion_executions': 'id', 'ingestion_subjects': 'id'}
    if table not in allowed or key != allowed[table]:
        raise ValueError('Unsupported ingestion lock')
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    row = db.execute(f'SELECT * FROM {table} WHERE {key}=?' + suffix, (value,)).fetchone()
    if row is None:
        raise ValueError('Missing ingestion row: ' + table)
    return row


def canonical_workspace(db, workspace_id):
    """Resolve and lock aliases in stable order before any resource or job lock."""
    expected, current = {}, identifier(workspace_id)
    while current is not None:
        if current in expected or len(expected) >= 32:
            raise ValueError('Invalid workspace alias chain')
        row = db.execute('SELECT canonical_id FROM contest_workspaces WHERE id=?', (current,)).fetchone()
        if row is None:
            raise ValueError('Unknown workspace')
        expected[current], current = row['canonical_id'], row['canonical_id']
    for key in sorted(expected):
        row = locked_row(db, 'contest_workspaces', 'id', key)
        if row['canonical_id'] != expected[key]:
            raise ValueError('Workspace alias changed; retry transaction')
    return next(key for key, target in expected.items() if target is None)
