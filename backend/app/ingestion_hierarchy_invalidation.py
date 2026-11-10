"""Retract descendant catalog evidence in bounded turns without locking parent heads."""
import time

from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import canonical_workspace, identifier, lock_admission_pool, lock_workspace_plan, transaction, workspace_plan
from .ingestion_hierarchy_context import current_workspace_pointer


def hierarchy_publication_pending(db, include_paused=True):
    """Keep an old snapshot marked pending until hierarchy retractions have been projected."""
    from .ingestion_lead_admission import lead_handoff_pending
    if lead_handoff_pending(db):
        return True
    from .ingestion_hierarchy_grants import grant_backfill_pending
    if grant_backfill_pending(db):
        return True
    # A paused source cannot run its retraction. Its affected records are
    # omitted from raw snapshots and guarded at read time until it resumes.
    paused = '' if include_paused else " AND COALESCE(route.mode,'')<>'paused'"
    if db.execute("""SELECT 1 FROM gazette_replay_events event LEFT JOIN ingestion_routes route
        ON route.id='source:' || event.source_id
        WHERE event.state<>'complete'""" + paused + ' LIMIT 1').fetchone() is not None:
        return True
    return db.execute('''SELECT 1 FROM ingestion_hierarchy_invalidations WHERE state='pending'
        UNION ALL SELECT 1 FROM ingestion_hierarchy_projection_fences fence
        JOIN ingestion_projection_requests request ON request.workspace_id=fence.workspace_id
        WHERE request.applied_generation<fence.generation LIMIT 1''').fetchone() is not None


def dispatch_hierarchy_invalidations(repo, sources=None, limit=100):
    """Advance at most one hundred current descendant pointers across selected-source events."""
    if sources is not None and not isinstance(sources, (set, list, tuple)) or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid hierarchy invalidation scope')
    sources = sorted({identifier(source) for source in sources}) if sources is not None else None
    from .ingestion_hierarchy_grants import backfill_grant_dependencies
    backfill_grant_dependencies(repo, limit)
    if sources == []:
        return []
    condition, params = _selected(sources)
    try:
        repaired = _repair_alias_fences(repo, condition, params, min(limit, 64))
    except RouteChanged:
        repaired = 0
    remaining = limit - repaired
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('hierarchy_invalidations','',0) ON CONFLICT DO NOTHING")
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='hierarchy_invalidations'").fetchone()[0]
        query = "SELECT item.id FROM ingestion_hierarchy_invalidations item JOIN ingestion_routes route ON route.id='source:' || item.source_id AND route.mode='v2' WHERE item.state='pending' AND " + condition + ' AND item.id>? ORDER BY item.id LIMIT 100'
        events = db.execute(query, (*params, cursor)).fetchall()
        if not events and cursor:
            events = db.execute(query, (*params, '')).fetchall()
    for event in events:
        if remaining <= 0:
            break
        try:
            remaining -= _advance_event(repo, event['id'], remaining)
        except RouteChanged:
            pass
        with transaction(repo) as db:
            db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='hierarchy_invalidations'",
                       (event['id'], int(time.time())))
    return []


def _advance_event(repo, event_id, limit):
    # Workspace plans deliberately cap one complete alias lock set at 64.
    limit = min(limit, 64)
    with transaction(repo) as db:
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        event = db.execute('SELECT * FROM ingestion_hierarchy_invalidations WHERE id=?' + suffix, (event_id,)).fetchone()
        if event is None or event['state'] != 'pending':
            return 0
        capture_routes(db, ['shared-resources', 'source:' + event['source_id']], 'v2')
        candidates, params = _affected_workspaces(db, event)
        rows = db.execute('SELECT DISTINCT workspace_id FROM (' + candidates + ') affected WHERE workspace_id>? ORDER BY workspace_id LIMIT ?',
                          (*params, event['cursor'], limit)).fetchall()
        workspaces = sorted({row['workspace_id'] for row in rows})
        if workspaces:
            lock_admission_pool(db)
            lock_workspace_plan(db, workspace_plan(db, workspaces))
        dirtied = set()
        for row in rows:
            # Admission/merge can replace either identity or independent ownership
            # while this producer waits for the pool; never act on an old selection.
            canonical = canonical_workspace(db, row['workspace_id'])
            current = db.execute('SELECT 1 FROM (' + candidates + ') affected WHERE workspace_id IN (?,?) LIMIT 1',
                                 (*params, row['workspace_id'], canonical)).fetchone()
            if current is not None and canonical not in dirtied:
                _dirty_workspace(db, event['source_id'], canonical)
                dirtied.add(canonical)
        cursor = rows[-1]['workspace_id'] if rows else event['cursor']
        db.execute('''UPDATE ingestion_hierarchy_invalidations SET cursor=?,state=?,updated_at=? WHERE id=?''',
            (cursor, 'complete' if len(rows) < limit else 'pending', int(time.time()), event_id))
        return len(rows)


def _affected_workspaces(db, event):
    from .ingestion_hierarchy_grants import grant_dependency_query
    identity = '''SELECT pointer.workspace_id FROM ingestion_hierarchy_dependencies pointer
        JOIN contest_workspaces workspace ON workspace.id=pointer.workspace_id
        WHERE pointer.source_id=? AND pointer.page_url=? AND pointer.page_fingerprint=?
        AND ''' + current_workspace_pointer(db)
    params = (event['source_id'], event['page_url'], event['input_fingerprint'])
    return identity + ' UNION ALL ' + grant_dependency_query(), (*params, *params)


def _dirty_workspace(db, source, workspace):
    generation = db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
        ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1
        RETURNING desired_generation''', (workspace,)).fetchone()[0]
    db.execute('''INSERT INTO ingestion_hierarchy_projection_fences VALUES (?,?,?,?) ON CONFLICT(workspace_id)
        DO UPDATE SET source_id=excluded.source_id,generation=excluded.generation,updated_at=excluded.updated_at''',
        (workspace, source, generation, int(time.time())))


def account_hierarchy_invalidations(repo, db, selected):
    """Return selected-source pending retraction stages and bounded public examples."""
    ids, items, total = sorted(selected), [], 0
    for offset in range(0, len(ids), 500):
        batch = ids[offset:offset + 500]
        marks = ','.join('?' for _ in batch)
        route = " JOIN ingestion_routes route ON route.id='source:' || item.source_id AND route.mode IN ('v2','paused','shadow') "
        where = ' WHERE item.source_id IN (' + marks + ") AND item.state='pending'"
        total += db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_invalidations item' + route + where, tuple(batch)).fetchone()[0]
        rows = db.execute('SELECT item.source_id,item.page_url,MAX(item.updated_at) AS updated_at FROM ingestion_hierarchy_invalidations item'
            + route + where + ' GROUP BY item.source_id,item.page_url ORDER BY updated_at DESC,item.source_id,item.page_url LIMIT 20', tuple(batch)).fetchall()
        items.extend({'source_id': row['source_id'], 'source_label': selected[row['source_id']]['label'],
            'url': row['page_url'], 'reason': 'hierarchy_parent_changed', 'checked_at': row['updated_at']} for row in rows)
        joins = ''' JOIN ingestion_projection_requests request ON request.workspace_id=item.workspace_id
            JOIN contest_workspaces workspace ON workspace.id=item.workspace_id'''
        where = ' WHERE item.source_id IN (' + marks + ') AND request.applied_generation<item.generation'
        total += db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_projection_fences item' + route + joins + where,
                            tuple(batch)).fetchone()[0]
        url = repo._json_field(db, 'workspace.payload', 'source_url')
        rows = db.execute('SELECT item.source_id,MAX(item.updated_at) AS updated_at,' + url + ' AS url FROM ingestion_hierarchy_projection_fences item'
            + route + joins + where + ' GROUP BY item.source_id,' + url + ' ORDER BY updated_at DESC,item.source_id,url LIMIT 20', tuple(batch)).fetchall()
        items.extend({'source_id': row['source_id'], 'source_label': selected[row['source_id']]['label'],
            'url': row['url'], 'reason': 'hierarchy_projection_pending',
            'checked_at': row['updated_at']} for row in rows)
    items.sort(key=lambda row: (-row['checked_at'], row['source_id'], row['url'], row['reason']))
    return {'total': total, 'items': items[:20]}


def _selected(sources):
    if sources is None:
        return '1=1', ()
    clauses = ['item.source_id IN (' + ','.join('?' for _ in sources[offset:offset + 500]) + ')'
               for offset in range(0, len(sources), 500)]
    return '(' + ' OR '.join(clauses) + ')', tuple(sources)


def _repair_alias_fences(repo, condition, params, limit):
    with transaction(repo) as db:
        rows = db.execute('''SELECT item.workspace_id,item.source_id FROM ingestion_hierarchy_projection_fences item
            JOIN contest_workspaces workspace ON workspace.id=item.workspace_id
            JOIN ingestion_projection_requests request ON request.workspace_id=item.workspace_id
            JOIN ingestion_routes route ON route.id='source:' || item.source_id AND route.mode='v2'
            WHERE workspace.canonical_id IS NOT NULL AND request.applied_generation<item.generation AND '''
            + condition + ' ORDER BY item.updated_at,item.workspace_id LIMIT ?', (*params, limit)).fetchall()
        if not rows:
            return 0
        lock_admission_pool(db)
        lock_workspace_plan(db, workspace_plan(db, [row['workspace_id'] for row in rows]))
        for row in rows:
            capture_routes(db, ['shared-resources', 'source:' + row['source_id']], 'v2')
            _dirty_workspace(db, row['source_id'], canonical_workspace(db, row['workspace_id']))
            db.execute('DELETE FROM ingestion_hierarchy_projection_fences WHERE workspace_id=?', (row['workspace_id'],))
        return len(rows)
