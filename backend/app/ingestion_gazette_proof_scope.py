"""Protect staged gazette replay against concurrent old-act proof admission."""
from .ingestion_storage import identity


def lock_replay_scope(db, source_id, resource_key, revision, shared):
    """Acquire a nonblocking source/resource/version proof lock until transaction end."""
    if not hasattr(db, 'raw'):
        return
    from .ingestion_storage import IngestionContention
    key = int(identity({'source': source_id, 'resource': resource_key, 'revision': revision})[:16], 16)
    if key >= 1 << 63:
        key -= 1 << 64
    method = 'pg_try_advisory_xact_lock_shared' if shared else 'pg_try_advisory_xact_lock'
    if not db.execute('SELECT ' + method + '(?)', (key,)).fetchone()[0]:
        raise IngestionContention('Gazette replay proof scope is busy')
