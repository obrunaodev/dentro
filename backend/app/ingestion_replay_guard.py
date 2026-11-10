"""Hide catalog claims while affected gazette evidence is being reconciled."""
from contextlib import contextmanager, nullcontext


@contextmanager
def replay_read_lock(repo):
    """Keep snapshot reads and replay evidence checks in one guarded read interval."""
    with repo.connection() as db:
        if hasattr(db, 'raw'):
            db.execute('SELECT pg_advisory_xact_lock_shared(74201946)')
            db.execute('SELECT id FROM catalog_state WHERE id=1 FOR SHARE').fetchone()
        else:
            db.execute('BEGIN')
            db.execute('SELECT id FROM catalog_state WHERE id=1').fetchone()
        yield db


def replay_review_allowed(db):
    """Prevent manual review while any replay has unpublished evidence changes."""
    from .page_validation_publication import validation_review_pending
    if validation_review_pending(db):
        return False
    return db.execute('''SELECT 1 FROM gazette_replay_events event JOIN catalog_state catalog ON catalog.id=1
        WHERE event.state<>'complete' OR event.required_published_revision IS NULL
           OR catalog.published_revision<event.required_published_revision LIMIT 1''').fetchone() is None


def pending_replay_workspaces(repo, identities, connection=None, paused_only=False):
    """Return requested workspace IDs affected by pending gazette replays."""
    if (not isinstance(identities, (list, tuple, set)) or any(not isinstance(item, str) or not item for item in identities)
            or type(paused_only) is not bool):
        raise ValueError('Invalid workspace identities')
    if not identities:
        return set()
    affected = set()
    with replay_read_lock(repo) if connection is None else nullcontext(connection) as db:
        roots = _resolve_roots(db, identities)
        ids = sorted(set(roots.values()))
        from .page_validation_publication import validation_hidden_workspaces
        for start in range(0,len(ids),100):
            affected.update(validation_hidden_workspaces(repo,db,ids[start:start+100],for_publication=paused_only))
        event_filter = ("event.state<>'complete' AND EXISTS (SELECT 1 FROM ingestion_routes route "
                        "WHERE route.id='source:' || event.source_id AND route.mode='paused')") if paused_only else \
            "(event.state<>'complete' OR event.required_published_revision IS NULL OR catalog.published_revision<event.required_published_revision)"
        if db.execute('SELECT 1 FROM gazette_replay_events event JOIN catalog_state catalog ON catalog.id=1 WHERE ' + event_filter + ' LIMIT 1').fetchone() is None:
            return {item for item,root in roots.items() if root in affected}
        resource = repo._json_field(db, 'record.payload', 'unit_locator', 'resource_key')
        for start in range(0, len(ids), 100):
            batch = ids[start:start + 100]
            marks = ','.join('?' for _ in batch)
            sql = '''WITH RECURSIVE aliases(root,id) AS (
                SELECT id,id FROM contest_workspaces WHERE id IN (''' + marks + ''')
                UNION SELECT aliases.root,child.id FROM aliases JOIN contest_workspaces child
                ON child.canonical_id=aliases.id
            ) SELECT DISTINCT aliases.root FROM aliases WHERE EXISTS (
                SELECT 1 FROM gazette_replay_events event JOIN gazette_indexing edition ON edition.id=event.index_id
                JOIN catalog_state catalog ON catalog.id=1 WHERE ''' + event_filter + ''' AND (
                    EXISTS (SELECT 1 FROM workspace_record_links link JOIN discovery_record_versions record
                        ON record.source_id=link.source_id AND record.record_key=link.record_key AND record.revision=link.revision
                        WHERE link.workspace_id=aliases.id AND link.source_id=event.source_id AND ''' + resource + '''=edition.resource_key)
                    OR EXISTS (SELECT 1 FROM ingestion_resource_grants grant_row WHERE grant_row.workspace_id=aliases.id
                        AND grant_row.source_id=event.source_id AND grant_row.resource_key=edition.resource_key)
                )
            )'''
            affected.update(row['root'] for row in db.execute(sql, tuple(batch)).fetchall())
    return {item for item, root in roots.items() if root in affected}


def _resolve_roots(db, identities):
    roots = {item: item for item in identities}
    seen = {item: set() for item in identities}
    for _ in range(32):
        current = sorted(set(roots.values()))
        opportunity_aliases, workspace_aliases = {}, {}
        for start in range(0, len(current), 100):
            batch = current[start:start + 100]
            marks = ','.join('?' for _ in batch)
            opportunity_aliases.update((row['alias_id'], row['canonical_id']) for row in db.execute(
                'SELECT alias_id,canonical_id FROM opportunity_aliases WHERE alias_id IN (' + marks + ')', tuple(batch)))
            workspace_aliases.update((row['id'], row['canonical_id']) for row in db.execute(
                'SELECT id,canonical_id FROM contest_workspaces WHERE canonical_id IS NOT NULL AND id IN (' + marks + ')', tuple(batch)))
        changed = False
        for item, value in roots.items():
            target = opportunity_aliases.get(value) or workspace_aliases.get(value)
            if target is None:
                continue
            if value in seen[item]:
                raise ValueError('Invalid workspace alias cycle')
            seen[item].add(value)
            roots[item] = target
            changed = True
        if not changed:
            return roots
    raise ValueError('Workspace alias chain exceeds limit')
