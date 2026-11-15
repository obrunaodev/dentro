"""Resume a bounded import of retained discovery metadata into concurso workspaces."""
import json
import re

from .contest_workspaces import record_workspace
from .job_queue import verify_lease
from .collection import selected_publication_source
from .observation_inputs import observation_input, recheck_input


def backfill_workspaces(repo, job):
    """Import at most 200 retained listing records without downloading or invoking AI."""
    with repo.connection() as db:
        verify_lease(db, job)
        cursor = db.execute('SELECT * FROM workspace_scan WHERE id=1').fetchone()
        rows = db.execute('''SELECT * FROM contest_candidates WHERE action<>'exclude'
            AND (source_id>? OR source_id=? AND url>?) ORDER BY source_id,url LIMIT 200''',
            (cursor['source_id'], cursor['source_id'], cursor['url'])).fetchall()
    imported, selected_sources = 0, {}
    for row in rows:
        metadata = json.loads(row['payload'])
        if not re.search(r'concurso|edital', metadata['title'], re.I):
            continue
        with repo.connection() as db:
            url = repo._json_field(db, 'source_observations.payload', 'url')
            observed = db.execute(f'''SELECT source_observations.rowid AS id FROM source_observations
                WHERE run_id=? AND {url}=? ORDER BY source_observations.rowid DESC LIMIT 1''',
                (row['last_seen_run'], row['url'])).fetchone()
            if observed is not None:
                observed = observation_input(db, observed['id'], row['source_id'])
        if observed is None:
            continue
        observation = {**json.loads(observed['payload']), 'id': observed['id']}
        if row['source_id'] not in selected_sources:
            selected_sources[row['source_id']] = selected_publication_source(repo, row['source_id'], observation)
        if not selected_sources[row['source_id']]:
            continue
        with repo.connection() as db:
            verify_lease(db, job)
            recheck_input(db, observed['storage_token'], observed['id'], row['source_id'])
            imported += record_workspace(db, row['source_id'], observation) is not None
    with repo.connection() as db:
        verify_lease(db, job)
        if rows:
            db.execute('UPDATE workspace_scan SET source_id=?,url=?,complete=0 WHERE id=1', (rows[-1]['source_id'], rows[-1]['url']))
        else:
            db.execute('UPDATE workspace_scan SET complete=1 WHERE id=1')
    return {'scanned': len(rows), 'imported': imported, 'complete': not rows}
