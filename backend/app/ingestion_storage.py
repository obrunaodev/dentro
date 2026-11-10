"""Validate and lock the shared storage boundaries used by ingestion stages."""
import hashlib
import json
from contextlib import contextmanager


class IngestionContention(Exception):
    """Signal transient lock contention without declaring evidence stale."""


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


def workspace_plan(db, workspace_ids):
    """Snapshot a bounded alias set before choosing the transaction's complete lock set."""
    if not isinstance(workspace_ids, (list, tuple)) or not 1 <= len(workspace_ids) <= 64:
        raise ValueError('Invalid workspace lock set')
    expected, roots = {}, {}
    for requested in workspace_ids:
        current, chain = identifier(requested), set()
        while current is not None:
            if current in chain or len(chain) >= 32:
                raise ValueError('Invalid workspace alias chain')
            chain.add(current)
            if current not in expected:
                row = db.execute('SELECT canonical_id FROM contest_workspaces WHERE id=?', (current,)).fetchone()
                if row is None:
                    raise ValueError('Unknown workspace')
                expected[current] = row['canonical_id']
            following = expected[current]
            if following is None:
                roots[requested] = current
            current = following
    return {'aliases': expected, 'roots': roots}


def lock_workspace_plan(db, plan):
    """Lock every planned workspace in ID order and reject a changed alias graph."""
    if not isinstance(plan, dict) or set(plan) != {'aliases', 'roots'}:
        raise ValueError('Invalid workspace lock plan')
    for key in sorted(plan['aliases']):
        row = locked_row(db, 'contest_workspaces', 'id', key)
        if row['canonical_id'] != plan['aliases'][key]:
            raise ValueError('Workspace alias changed; retry transaction')
    return plan['roots']


def canonical_workspace(db, workspace_id):
    """Resolve and lock aliases in stable order before any resource or job lock."""
    return lock_workspace_plan(db, workspace_plan(db, [workspace_id]))[workspace_id]


def lock_admission_pool(db):
    """Serialize processing admission and identity merges before subject or workspace locks."""
    if hasattr(db, 'raw'):
        db.execute('SELECT pg_advisory_xact_lock(74201946)')


def try_lock_admission_pool(db):
    """Acquire the pool without waiting while earlier evidence locks are held."""
    if hasattr(db, 'raw') and not db.execute('SELECT pg_try_advisory_xact_lock(74201946)').fetchone()[0]:
        raise IngestionContention('Ingestion admission pool is busy')
