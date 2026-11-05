"""Restore declared catalog cohorts without rewinding facts, users or publication revisions."""
import json
import time
from datetime import datetime, timezone

from .ingestion_publication import _store_record
from .ingestion_routes import RouteChanged, _lock_routes
from .ingestion_storage import encode, identifier, lock_workspace_plan, transaction, workspace_plan


def checkpoint_catalog(repo, checkpoint_id, workspace_ids):
    """Capture at most 64 explicitly identified workspaces while their producers are paused."""
    identifier(checkpoint_id)
    if (not isinstance(workspace_ids, (list, tuple)) or not 1 <= len(workspace_ids) <= 64
            or any(not isinstance(value, str) for value in workspace_ids)
            or len(set(workspace_ids)) != len(workspace_ids)):
        raise ValueError('A checkpoint requires one to 64 distinct workspace IDs')
    ids = sorted(identifier(value) for value in workspace_ids)
    with transaction(repo) as db:
        sources = _workspace_sources(db, ids)
        routes = _lock_owners(db, sources, 'paused')
        previous = db.execute('SELECT payload FROM ingestion_catalog_checkpoints WHERE id=?', (checkpoint_id,)).fetchone()
        manifest = {'workspaces': ids, 'sources': sources, 'routes': routes}
        if previous is not None:
            if json.loads(previous['payload']) != manifest:
                raise ValueError('Checkpoint ID already belongs to another manifest')
            return {'checkpoint_id': checkpoint_id, 'captured': len(ids)}
        _lock_manifest_workspaces(db, ids)
        if _workspace_sources(db, ids) != sources:
            raise RouteChanged('Checkpoint source identity changed')
        _drained(db, ids, sources)
        db.execute("INSERT INTO ingestion_catalog_checkpoints VALUES (?,'captured',?,NULL,?)",
                   (checkpoint_id, encode(manifest), int(time.time())))
        for workspace in ids:
            opportunity = db.execute('SELECT payload,category FROM opportunities WHERE id=?', (workspace,)).fetchone()
            record = db.execute('SELECT payload FROM catalog_records WHERE opportunity_id=?', (workspace,)).fetchone()
            item = {'opportunity': dict(opportunity) if opportunity is not None else None,
                    'record': record['payload'] if record is not None else None}
            db.execute('INSERT INTO ingestion_catalog_checkpoint_items VALUES (?,?,?)', (checkpoint_id, workspace, encode(item)))
    return {'checkpoint_id': checkpoint_id, 'captured': len(ids)}


def restore_catalog(repo, checkpoint_id):
    """Restore only checkpointed catalog content under a new monotonic revision."""
    identifier(checkpoint_id)
    with transaction(repo) as db:
        checkpoint, manifest = _checkpoint(db, checkpoint_id)
        _lock_owners(db, manifest['sources'], 'paused')
        checkpoint, manifest = _checkpoint(db, checkpoint_id, lock=True)
        if checkpoint['state'] == 'restored':
            return {'checkpoint_id': checkpoint_id, 'revision': checkpoint['restored_revision'], 'publication': 'pending'}
        if checkpoint['state'] != 'captured':
            raise ValueError('A resumed checkpoint cannot restore again; capture a new checkpoint')
        ids = manifest['workspaces']
        _lock_manifest_workspaces(db, ids)
        if _workspace_sources(db, ids) != manifest['sources']:
            raise RouteChanged('Rollback manifest publisher changed')
        _drained(db, ids, manifest['sources'])
        rows = db.execute('SELECT * FROM ingestion_catalog_checkpoint_items WHERE checkpoint_id=? ORDER BY workspace_id',
                          (checkpoint_id,)).fetchall()
        for row in rows:
            _restore_item(db, row['workspace_id'], json.loads(row['payload']))
        # A restoration is a new publication, even if its bytes equal an earlier catalog.
        revision = db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1 RETURNING revision').fetchone()['revision']
        db.execute("UPDATE ingestion_catalog_checkpoints SET state='restored',restored_revision=? WHERE id=?", (revision, checkpoint_id))
    return {'checkpoint_id': checkpoint_id, 'revision': revision, 'publication': 'pending'}


def resume_catalog(repo, checkpoint_id):
    """Dirty retained workspace projections after an explicitly authorized v2 owner change."""
    identifier(checkpoint_id)
    with transaction(repo) as db:
        checkpoint, manifest = _checkpoint(db, checkpoint_id)
        _lock_owners(db, manifest['sources'], 'v2')
        checkpoint, manifest = _checkpoint(db, checkpoint_id, lock=True)
        if checkpoint['state'] == 'resumed':
            return {'checkpoint_id': checkpoint_id, 'projections_requested': len(manifest['workspaces'])}
        if checkpoint['state'] != 'restored':
            raise ValueError('Restore the checkpoint before resuming projections')
        _lock_manifest_workspaces(db, manifest['workspaces'])
        if _workspace_sources(db, manifest['workspaces']) != manifest['sources']:
            raise RouteChanged('Resume manifest publisher changed')
        for workspace in manifest['workspaces']:
            db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
                ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''',
                (workspace,))
        db.execute("UPDATE ingestion_catalog_checkpoints SET state='resumed' WHERE id=?", (checkpoint_id,))
    return {'checkpoint_id': checkpoint_id, 'projections_requested': len(manifest['workspaces'])}


def _workspace_sources(db, ids):
    sources = set()
    for workspace in ids:
        row = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()
        if row is None:
            raise ValueError('Unknown checkpoint workspace')
        source = json.loads(row['payload']).get('identity_evidence', {}).get('source_id')
        sources.add(identifier(source))
    return sorted(sources)


def _lock_manifest_workspaces(db, ids):
    roots = lock_workspace_plan(db, workspace_plan(db, ids))
    if any(key != value for key, value in roots.items()):
        raise RouteChanged('Catalog manifest identity changed; reconcile its aliases first')


def _lock_owners(db, sources, mode):
    domains = ['shared-resources', 'catalog-publication', *('source:' + source for source in sources)]
    _lock_routes(db, domains)
    epochs = {}
    for domain in domains:
        row = db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?', (domain,)).fetchone()
        if row is None or row['mode'] != mode:
            raise RouteChanged('Catalog maintenance requires ' + mode + ' ownership: ' + domain)
        epochs[domain] = row['epoch']
    return epochs


def _checkpoint(db, key, lock=False):
    suffix = ' FOR UPDATE' if lock and hasattr(db, 'raw') else ''
    row = db.execute('SELECT * FROM ingestion_catalog_checkpoints WHERE id=?' + suffix, (key,)).fetchone()
    if row is None:
        raise ValueError('Unknown catalog checkpoint')
    return row, json.loads(row['payload'])


def _drained(db, ids, sources):
    from .repository import LocalRepository
    # Ownership epochs fence old writers; the queue lock also closes the claim/check race.
    if hasattr(db, 'raw'):
        db.execute('LOCK TABLE worker_jobs IN SHARE ROW EXCLUSIVE MODE')
    source = LocalRepository._json_field(db, 'payload', 'source_id')
    workspace = LocalRepository._json_field(db, 'payload', 'opportunity_id')
    active = db.execute("""SELECT 1 FROM worker_jobs WHERE state='running' AND lease_until>?
        AND (kind='catalog_publish' OR """ + source + ' IN (' + ','.join('?' for _ in sources) + ') OR '
        + workspace + ' IN (' + ','.join('?' for _ in ids) + ')) LIMIT 1', (int(time.time()), *sources, *ids)).fetchone()
    if active is not None:
        raise ValueError('Affected processing and publication leases must drain before catalog maintenance')
    turns = db.execute("""SELECT 1 FROM processing_turns turn JOIN ingestion_subjects subject ON subject.id=turn.subject_id
        WHERE turn.state IN ('running','stopping') AND subject.kind='workspace' AND subject.reference_id IN ("""
        + ','.join('?' for _ in ids) + ') LIMIT 1', ids).fetchone()
    if turns is not None:
        raise ValueError('Affected CPU children must exit before catalog maintenance')


def _restore_item(db, workspace, item):
    previous = item['opportunity']
    current = db.execute('SELECT payload,category FROM opportunities WHERE id=?', (workspace,)).fetchone()
    if previous is None:
        if current is not None:
            db.execute("UPDATE opportunities SET category='review' WHERE id=?", (workspace,))
            _store_record(db, workspace, None)
        return
    db.execute('''INSERT INTO opportunities VALUES (?,?,?) ON CONFLICT(id)
        DO UPDATE SET payload=excluded.payload,category=excluded.category''', (workspace, previous['payload'], previous['category']))
    db.execute('INSERT INTO opportunity_versions(opportunity_id,payload,category,recorded_at) VALUES (?,?,?,?)',
               (workspace, previous['payload'], previous['category'], datetime.now(timezone.utc).isoformat()))
    _store_record(db, workspace, item['record'])
