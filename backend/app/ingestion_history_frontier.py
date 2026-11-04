"""Expose one historical edition per source without flooding the fair CPU subject queue."""
import time

from .ingestion_routes import RouteChanged
from .ingestion_storage import identifier, transaction


def history_admission(db, index_id):
    """Keep a source on one active partition and one edition until that edition yields a disposition."""
    identifier(index_id)
    lane = db.execute('SELECT * FROM gazette_index_lanes WHERE index_id=?', (index_id,)).fetchone()
    if lane is None or lane['lane'] == 'current':
        return True
    if hasattr(db, 'raw'):
        db.execute('SELECT pg_advisory_xact_lock(hashtext(?))', ('ingestion-history:' + lane['source_id'],))
    candidate = _candidate(db, lane['source_id'])
    if candidate is None or candidate['index_id'] != index_id:
        return False
    db.execute('''INSERT INTO ingestion_history_frontiers VALUES (?,?,?,?)
        ON CONFLICT(source_id) DO UPDATE SET partition_key=excluded.partition_key,
        index_id=excluded.index_id,updated_at=excluded.updated_at''',
        (lane['source_id'], candidate['partition_key'], index_id, int(time.time())))
    return True


def _candidate(db, source):
    current = db.execute('''SELECT f.*,i.state,r.raw_revision AS latest_raw,i.raw_revision FROM ingestion_history_frontiers f
        JOIN gazette_indexing i ON i.id=f.index_id JOIN ingestion_resource_state r ON r.resource_key=i.resource_key
        WHERE f.source_id=?''', (source,)).fetchone()
    if current is not None and current['state'] in ('ready', 'running') and current['raw_revision'] == current['latest_raw']:
        return dict(current)
    partition = current['partition_key'] if current is not None else ''
    row = db.execute('''SELECT l.index_id,l.partition_key FROM gazette_index_lanes l
        JOIN gazette_indexing i ON i.id=l.index_id JOIN ingestion_resource_state r ON r.resource_key=i.resource_key
        WHERE l.source_id=? AND l.lane='historical' AND i.raw_revision=r.raw_revision
        AND i.state IN ('ready','running') ORDER BY CASE WHEN l.partition_key=? THEN 0 ELSE 1 END,
        l.partition_key,CASE WHEN l.published_at IS NULL THEN 1 ELSE 0 END,l.published_at,l.index_id LIMIT 1''',
        (source, partition)).fetchone()
    return dict(row) if row is not None else None


def dispatch_history_frontiers(repo, limit=100):
    """Repair only each source's selected historical handoff; never ready every retained edition."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid historical frontier batch')
    sources = _source_batch(repo, limit)
    from .ingestion_gazette import schedule_edition
    jobs = []
    for source in sources:
        with repo.connection() as db:
            candidate = _candidate(db, source['source_id'])
        if candidate is None:
            continue
        try:
            job = schedule_edition(repo, candidate['index_id'])
        except RouteChanged:
            # A paused/revoked owner retains evidence but cannot dispatch this lane.
            continue
        if job is not None:
            jobs.append(job)
    return jobs


def _source_batch(repo, limit):
    with transaction(repo) as db:
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        after = db.execute('SELECT after_source FROM ingestion_history_dispatch WHERE id=1' + suffix).fetchone()[0]
        query = '''SELECT DISTINCT l.source_id FROM gazette_index_lanes l JOIN gazette_indexing i ON i.id=l.index_id
            WHERE l.lane='historical' AND i.state IN ('ready','running') AND l.source_id>?
            ORDER BY l.source_id LIMIT ?'''
        rows = db.execute(query, (after, limit)).fetchall()
        if not rows and after:
            rows = db.execute(query, ('', limit)).fetchall()
        db.execute('UPDATE ingestion_history_dispatch SET after_source=? WHERE id=1',
                   (rows[-1]['source_id'] if rows else '',))
    return rows
