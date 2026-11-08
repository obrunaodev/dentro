"""Recheck linked allocation evidence in bounded scheduler turns."""
import json
import time

from .ingestion_storage import transaction


def dispatch_allocation_rechecks(repo, now=None, limit=64):
    """Queue due linked editions independently of current account selections."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid allocation recheck limit')
    clock = int(time.time()) if now is None else now
    if type(clock) is not int or clock < 0:
        raise ValueError('Invalid allocation recheck time')
    with transaction(repo) as db:
        # Seed old links incrementally as well as newly retained relationships.
        db.execute('''INSERT INTO authorization_allocation_watches(workspace_id,next_check_at)
            SELECT DISTINCT e.workspace_id,0 FROM authorization_editions e
            LEFT JOIN authorization_allocation_watches watch ON watch.workspace_id=e.workspace_id
            WHERE watch.workspace_id IS NULL ORDER BY e.workspace_id LIMIT ? ON CONFLICT DO NOTHING''', (limit,))
        suffix = ' FOR UPDATE OF watch SKIP LOCKED' if hasattr(db, 'raw') else ''
        rows = db.execute('''SELECT watch.workspace_id,workspace.payload FROM authorization_allocation_watches watch
            JOIN contest_workspaces workspace ON workspace.id=watch.workspace_id
            WHERE watch.next_check_at<=? ORDER BY watch.next_check_at,watch.workspace_id LIMIT ?''' + suffix,
            (clock, limit)).fetchall()
        selected = []
        for row in rows:
            payload = json.loads(row['payload'])
            source = payload.get('identity_evidence', {}).get('source_id')
            db.execute('UPDATE authorization_allocation_watches SET next_check_at=? WHERE workspace_id=?',
                       (clock + 60, row['workspace_id']))
            if not isinstance(source, str):
                continue
            db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
                ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''',
                (row['workspace_id'],))
            selected.append((row['workspace_id'], source))
    from .ingestion_projection import _enqueue_projection
    jobs = []
    for workspace, source in selected:
        job = _enqueue_projection(repo, workspace, source)
        if job is not None:
            jobs.append(job)
    return jobs
