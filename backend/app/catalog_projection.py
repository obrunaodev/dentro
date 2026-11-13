"""Prepare changed concursos independently from classification and publish complete catalog generations."""
import hashlib
import json
import os
from pathlib import Path
import time

from .job_queue import JobQueue, verify_lease
from .catalog_window import catalog_window, within_catalog_window


class ProjectionSuperseded(RuntimeError):
    """Retry a catalog record when its source changed during preparation."""


def enabled():
    """Identify deployments using the asynchronous catalog pipeline."""
    return os.environ.get('DENTRO_INCREMENTAL_CATALOG') == '1'


def invalidate_catalog(db, opportunity_id):
    """Persist a new record revision and its queue handoff in the caller's transaction."""
    if not isinstance(opportunity_id, str) or not opportunity_id:
        raise ValueError('Invalid catalog opportunity')
    if not enabled():
        return
    now = int(time.time())
    db.execute('''INSERT INTO catalog_dirty(opportunity_id,generation,updated_at) VALUES (?,1,?)
        ON CONFLICT(opportunity_id) DO UPDATE SET generation=catalog_dirty.generation+1,updated_at=excluded.updated_at''',
        (opportunity_id, now))
    # The supplied transaction owns the handoff; this queue never opens a repository connection.
    key = 'catalog_project:' + hashlib.sha256(opportunity_id.encode()).hexdigest()
    JobQueue(None).enqueue('catalog_project', key, _publication_payload(db, {'opportunity_id': opportunity_id}), priority=30, transaction=db)


def _publication_payload(db, payload):
    from .ingestion_routes import capture_routes
    route = db.execute("SELECT mode FROM ingestion_routes WHERE id='catalog-publication'").fetchone()
    if route is not None and route['mode'] == 'v2':
        return {**payload, '_ingestion_fence': capture_routes(db, ['catalog-publication'], 'v2')}
    return payload


def invalidate_publication(repo, db, source_id, observation):
    """Invalidate existing concursos when new evidence arrives at a linked publication root."""
    if not enabled():
        return
    # Keep this expression identical to the existing URL index on both database adapters.
    url = "json_extract(source_observations.payload, '$.url')"
    reference = repo._json_field(db, 'opportunities.payload', 'observation_id')
    rows = db.execute(f'''WITH origins AS (
        SELECT source_observations.rowid AS id FROM source_observations
        JOIN source_runs ON source_runs.id=source_observations.run_id
        WHERE source_runs.source_id=? AND {url}=?
        ) SELECT opportunities.id FROM opportunities WHERE CAST({reference} AS BIGINT) IN (SELECT id FROM origins)
        UNION SELECT DISTINCT opportunity_id AS id FROM opportunity_evidence
        WHERE observation_id IN (SELECT id FROM origins)''', (source_id, observation['url'])).fetchall()
    for row in rows:
        invalidate_catalog(db, row['id'])


def bootstrap_catalog(repo, path):
    """Retain the existing public snapshot while independently preparing current records."""
    from .snapshot import read_snapshot
    with repo.connection() as db:
        if db.execute('SELECT initialized FROM catalog_state WHERE id=1').fetchone()['initialized']:
            return
    previous = read_snapshot(path)
    with repo.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT initialized FROM catalog_state WHERE id=1').fetchone()['initialized']:
            return
        for item in previous['items']:
            exists = db.execute("SELECT 1 FROM opportunities WHERE id=? AND category IN ('confirmed','unconfirmed')", (item['id'],)).fetchone()
            if exists:
                db.execute('''INSERT INTO catalog_records(opportunity_id,generation,payload,updated_at)
                    VALUES (?,0,?,?) ON CONFLICT(opportunity_id) DO NOTHING''',
                    (item['id'], json.dumps(item, ensure_ascii=False, sort_keys=True), int(time.time())))
        db.execute('UPDATE catalog_state SET initialized=1 WHERE id=1')


def _pending_projections(repo):
    day = catalog_window()['as_of']
    with repo.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        state = db.execute('SELECT * FROM catalog_state WHERE id=1').fetchone()
        if state['calendar_day'] != day:
            version = repo._json_field(db, 'opportunities.payload', 'details', 'ingestion_version')
            ids = db.execute("SELECT id FROM opportunities WHERE COALESCE(" + version + ",'0')<>'2' AND (category IN ('confirmed','unconfirmed') OR id IN (SELECT opportunity_id FROM catalog_records WHERE payload IS NOT NULL))").fetchall()
            for row in ids:
                invalidate_catalog(db, row['id'])
            db.execute('UPDATE catalog_state SET calendar_day=? WHERE id=1', (day,))
        version = repo._json_field(db, 'opportunity.payload', 'details', 'ingestion_version')
        rows = db.execute('''SELECT dirty.opportunity_id FROM catalog_dirty dirty
            JOIN opportunities opportunity ON opportunity.id=dirty.opportunity_id
            LEFT JOIN catalog_records record ON record.opportunity_id=dirty.opportunity_id
            WHERE (record.generation IS NULL OR dirty.generation>record.generation) AND COALESCE(''' + version + ", '0')<>'2' ORDER BY dirty.updated_at,dirty.opportunity_id LIMIT 100").fetchall()
    return state, rows


def _recover_catalog_job(queue, kind, key, payload, now):
    with queue.repo.connection() as db:
        payload = _publication_payload(db, payload)
    previous = queue.get(key)
    if previous and previous['state'] == 'dead' and now - previous['updated_at'] >= 300:
        queue.retry(previous['id'])
    return queue.enqueue(kind, key, payload, priority=30)


def dispatch_catalog(repo, path, now):
    """Recover coalesced updates and schedule at most one publisher at the configured interval."""
    if not isinstance(path, str) or type(now) is not int or now < 0:
        raise ValueError('Invalid catalog dispatch')
    if not enabled():
        return []
    bootstrap_catalog(repo, path)
    state, rows = _pending_projections(repo)
    queue, jobs = JobQueue(repo), []
    for row in rows:
        key = 'catalog_project:' + hashlib.sha256(row['opportunity_id'].encode()).hexdigest()
        job = _recover_catalog_job(queue, 'catalog_project', key, {'opportunity_id': row['opportunity_id']}, now)
        if job:
            jobs.append(job)
    interval = int(os.environ.get('DENTRO_CATALOG_PUBLISH_SECONDS', '30'))
    if not 5 <= interval <= 3600:
        raise ValueError('Invalid catalog publication interval')
    if state['revision'] > state['published_revision'] and now - state['last_published_at'] >= interval:
        job = _recover_catalog_job(queue, 'catalog_publish', 'catalog_publish', {}, now)
        if job:
            jobs.append(job)
    return jobs


def project_catalog(repo, job):
    """Prepare only the affected concurso and reject results superseded by a concurrent update."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid catalog projection job')
    opportunity_id = job['payload'].get('opportunity_id')
    if not isinstance(opportunity_id, str) or not opportunity_id:
        raise ValueError('Invalid catalog projection job')
    with repo.connection() as db:
        verify_lease(db, job)
        dirty = db.execute('SELECT generation FROM catalog_dirty WHERE opportunity_id=?', (opportunity_id,)).fetchone()
    if dirty is None:
        return None
    items = repo.public_records(opportunity_id=opportunity_id)
    item = next(iter(items), None)
    if item is not None:
        from .catalog_eligibility import catalog_eligibility
        item['catalog_eligibility'] = catalog_eligibility(item)
    # Keep prepared records for saved/history access; only the discovery snapshot applies age filtering.
    payload = json.dumps(item, ensure_ascii=False, sort_keys=True) if item is not None else None
    with repo.connection() as db:
        if not hasattr(db, 'raw'):
            db.execute('BEGIN IMMEDIATE')
        from .legacy_publication_validation import opportunity_current
        if payload is not None and not opportunity_current(db, opportunity_id, revision=item.get('revision')):
            payload = None
        locking = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        current = db.execute('SELECT generation FROM catalog_dirty WHERE opportunity_id=?' + locking, (opportunity_id,)).fetchone()
        verify_lease(db, job)
        if current['generation'] != dirty['generation']:
            raise ProjectionSuperseded('Concurso changed while preparing its catalog record')
        previous = db.execute('SELECT payload FROM catalog_records WHERE opportunity_id=?', (opportunity_id,)).fetchone()
        db.execute('''INSERT INTO catalog_records(opportunity_id,generation,payload,updated_at) VALUES (?,?,?,?)
            ON CONFLICT(opportunity_id) DO UPDATE SET generation=excluded.generation,payload=excluded.payload,updated_at=excluded.updated_at''',
            (opportunity_id, dirty['generation'], payload, int(time.time())))
        if previous is None or previous['payload'] != payload:
            db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1')
    return {'projected_opportunity': opportunity_id, 'generation': dirty['generation']}


def publish_catalog(repo, job, path):
    """Publish a consistent prepared generation with current legacy evidence fences."""
    from .snapshot import export_snapshot
    with repo.connection() as db:
        db.execute('BEGIN')
        verify_lease(db, job)
        state = db.execute('''SELECT catalog.revision,hierarchy.revision AS hierarchy_revision FROM catalog_state catalog
            JOIN ingestion_hierarchy_publication_state hierarchy ON hierarchy.id=catalog.id WHERE catalog.id=1''').fetchone()
        from .ingestion_hierarchy_invalidation import hierarchy_publication_pending
        if hierarchy_publication_pending(db, include_paused=False):
            return {'publication_pending': 'hierarchy_invalidations'}
        rows = db.execute('''SELECT opportunity_id,payload FROM catalog_records
            WHERE payload IS NOT NULL ORDER BY opportunity_id''').fetchall()
    from .ingestion_storage import transaction
    with transaction(repo) as db:
        verify_lease(db, job)
        # Match workspace merge's pool-before-catalog order and hold it until
        # export so aliases and evidence cannot change after mask selection.
        if hasattr(db, 'raw'):
            db.execute('SELECT pg_advisory_xact_lock_shared(74201946)')
        # Acquire evidence read fences before the publication row, matching validators
        # that lock their document before advancing the publication revision.
        from .legacy_publication_validation import opportunity_current
        current_rows = [row for row in rows if opportunity_current(db, row['opportunity_id'],
                        revision=json.loads(row['payload']).get('revision'))]
        locking = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        current = db.execute('SELECT published_revision FROM catalog_state WHERE id=1' + locking).fetchone()
        from .ingestion_hierarchy_invalidation import hierarchy_publication_pending
        if hierarchy_publication_pending(db, include_paused=False):
            return {'publication_pending': 'hierarchy_invalidations'}
        hierarchy_revision = db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
        if hierarchy_revision != state['hierarchy_revision']:
            return {'skipped_superseded_generation': state['revision']}
        if current['published_revision'] > state['revision']:
            return {'skipped_superseded_generation': state['revision']}
        from .ingestion_replay_guard import pending_replay_workspaces
        hidden = pending_replay_workspaces(repo, [row['opportunity_id'] for row in rows], connection=db, paused_only=True)
        items = [json.loads(row['payload']) for row in current_rows if row['opportunity_id'] not in hidden]
        result = export_snapshot(repo, path, records=items, replay_fenced=True)
        db.execute('UPDATE catalog_state SET published_revision=?,last_published_at=? WHERE id=1',
                   (state['revision'], int(time.time())))
    return {'snapshot_id': result['snapshot_id'], 'item_count': len(result['items']), 'generation': state['revision']}


def request_snapshot(repo, path):
    """Schedule production publication without making collection, classification or HTTP requests wait."""
    if not enabled():
        from .snapshot import export_snapshot
        return export_snapshot(repo, path)
    from .snapshot import read_snapshot
    dispatch_catalog(repo, path, int(time.time()))
    return {**read_snapshot(path), 'catalog_pending': catalog_publication_pending(repo)}


def catalog_publication_pending(repo):
    """Read whether retained catalog data awaits publication without scheduling any work."""
    if not enabled():
        return False
    with repo.connection() as db:
        pending = db.execute('''SELECT 1 FROM catalog_dirty dirty LEFT JOIN catalog_records record
            ON record.opportunity_id=dirty.opportunity_id
            WHERE record.generation IS NULL OR dirty.generation>record.generation
            UNION SELECT 1 FROM catalog_state WHERE revision>published_revision LIMIT 1''').fetchone()
        from .ingestion_hierarchy_invalidation import hierarchy_publication_pending
        hierarchy_pending = hierarchy_publication_pending(db)
    return pending is not None or hierarchy_pending


def catalog_items(repo, opportunity_id=None):
    """Read prepared public records without reconstructing histories in request or collection paths."""
    if opportunity_id is not None and (not isinstance(opportunity_id, str) or not opportunity_id):
        raise ValueError('Invalid catalog lookup')
    if not enabled():
        return repo.public_records() if opportunity_id is None else repo.public_records(opportunity_id=opportunity_id)
    with repo.connection() as db:
        rows = db.execute('SELECT payload FROM catalog_records WHERE payload IS NOT NULL' +
            (' AND opportunity_id=?' if opportunity_id is not None else '') + ' ORDER BY opportunity_id',
            (opportunity_id,) if opportunity_id is not None else ()).fetchall()
        from .legacy_publication_validation import opportunity_current
        return [item for row in rows if opportunity_current(db, (item := json.loads(row['payload']))['id'],
                                                          revision=item.get('revision'))]
