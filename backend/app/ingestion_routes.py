"""Fence source and shared-resource producers with durable ownership epochs."""
import hashlib
import json
import time

from .ingestion_storage import encode, identifier, transaction


class RouteChanged(RuntimeError):
    """Reject execution under a paused, replaced or incompatible producer owner."""


def _lock_routes(db, route_ids, shared=True):
    if hasattr(db, 'raw'):
        function = 'pg_advisory_xact_lock_shared' if shared else 'pg_advisory_xact_lock'
        for route_id in sorted(route_ids):
            key = int.from_bytes(hashlib.sha256(('ingestion-route:' + route_id).encode()).digest()[:8], 'big', signed=True)
            db.execute(f'SELECT {function}(?)', (key,))


def set_route(repo, route_id, mode, expected_epoch, receipt):
    """Change one owner only when the caller has the current durable epoch."""
    identifier(route_id)
    if mode not in ('legacy', 'shadow', 'v2', 'paused') or type(expected_epoch) is not int or expected_epoch < 0:
        raise ValueError('Invalid ingestion route change')
    if not receipt:
        raise ValueError('Route changes require a receipt')
    encoded = encode(receipt)
    with transaction(repo) as db:
        _lock_routes(db, [route_id], shared=False)
        row = db.execute('SELECT epoch FROM ingestion_routes WHERE id=?', (route_id,)).fetchone()
        epoch = 0 if row is None else row['epoch']
        if epoch != expected_epoch:
            raise RouteChanged('Ingestion route epoch changed: ' + route_id)
        db.execute('''INSERT INTO ingestion_routes(id,mode,epoch,receipt,updated_at) VALUES (?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET mode=excluded.mode,epoch=excluded.epoch,
            receipt=excluded.receipt,updated_at=excluded.updated_at''',
            (route_id, mode, epoch + 1, encoded, int(time.time())))
        if route_id.startswith('source:') and db.execute("SELECT 1 FROM gazette_replay_events WHERE source_id=? AND state<>'complete' LIMIT 1",
                                                         (route_id.removeprefix('source:'),)).fetchone():
            # A pause changes which claims may enter the raw snapshot; bump both
            # revisions so a concurrent publisher cannot commit an old selection.
            db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1')
            db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
    return epoch + 1


def job_route_ids(kind, payload):
    """Identify the independent source, shared-resource and publication ownership domains."""
    if not isinstance(kind, str) or not isinstance(payload, dict):
        raise ValueError('Invalid routed job')
    routes = []
    if 'source_id' in payload:
        routes.append('source:' + identifier(payload['source_id']))
    if kind in ('collection', 'history', 'workspace_backfill', 'semantic_index', 'layout_validation',
                'processing_recovery', 'publication_reassessment') or kind.startswith(('document_', 'contest_', 'extraction', 'catalog_extraction', 'ingestion_')):
        routes.append('shared-resources')
    if kind in ('catalog_project', 'catalog_publish'):
        routes.append('catalog-publication')
    if '_ingestion_fence' in payload:
        fence = payload['_ingestion_fence']
        if not isinstance(fence, dict) or not isinstance(fence.get('routes'), dict) or not fence['routes']:
            raise ValueError('Invalid ingestion fence')
        pinned = set(identifier(key) for key in fence['routes'])
        if fence.get('protocol') == 'v2' and not set(routes).issubset(pinned):
            raise ValueError('Ingestion fence omits a mandatory ownership route')
        return sorted(pinned | set(routes))
    return sorted(set(routes))


def capture_routes(db, route_ids, protocol):
    """Pin current ownership before creating durable work or touching resource rows."""
    if protocol not in ('legacy', 'v2') or not isinstance(route_ids, (list, tuple)) or not route_ids:
        raise ValueError('Invalid producer protocol')
    route_ids = sorted(set(identifier(key) for key in route_ids))
    _lock_routes(db, route_ids)
    epochs = {}
    for key in route_ids:
        row = db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?', (key,)).fetchone()
        if row is None:
            if protocol == 'v2':
                raise RouteChanged('Ingestion route is not configured: ' + key)
            continue
        # Shadow replay belongs to an isolated database, never a production canonical writer.
        allowed = ('v2',) if protocol == 'v2' else ('legacy',)
        if row['mode'] not in allowed:
            raise RouteChanged('Ingestion route does not allow ' + protocol + ': ' + key)
        epochs[key] = row['epoch']
    return {'protocol': protocol, 'routes': epochs}


def guard_routes(db, kind, payload):
    """Verify pinned route ownership before a request or canonical result is committed."""
    keys = job_route_ids(kind, payload)
    if not keys:
        return
    pinned = payload.get('_ingestion_fence')
    protocol = 'legacy' if pinned is None else pinned.get('protocol')
    current = capture_routes(db, keys, protocol)
    if pinned is not None and current != pinned:
        raise RouteChanged('Worker no longer owns its ingestion route epoch')


def routed_payload(db, kind, payload):
    """Attach route receipts without replacing a running task's original ownership."""
    if '_ingestion_fence' in payload:
        guard_routes(db, kind, payload)
        return payload
    keys = job_route_ids(kind, payload)
    if not keys:
        return payload
    protocol = 'legacy'
    if kind in ('coverage', 'source_validation', 'source_assessment', 'source_repair') and 'source_id' in payload:
        # Registry maintenance reads and validates publishers; it never becomes a
        # document producer merely because its channel is owned by ingestion v2.
        owner = db.execute('SELECT mode FROM ingestion_routes WHERE id=?', ('source:' + payload['source_id'],)).fetchone()
        if owner is not None and owner['mode'] == 'v2':
            protocol = 'v2'
    pinned = capture_routes(db, keys, protocol)
    return {**payload, '_ingestion_fence': pinned} if pinned['routes'] else payload


def verify_job_routes(db, job_id):
    """Read authoritative job routing rather than trusting a caller's copied payload."""
    row = db.execute('SELECT kind,payload FROM worker_jobs WHERE id=?', (job_id,)).fetchone()
    if row is not None:
        guard_routes(db, row['kind'], json.loads(row['payload']))
