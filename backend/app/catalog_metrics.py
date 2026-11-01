"""Build catalog coverage outside HTTP requests and publish one durable read model."""
import json
import time

from .job_queue import verify_lease


def refresh_metrics(repo, job):
    """Compute expensive corpus statistics in a leased worker, preserving the last good snapshot."""
    coverage = repo.collection_coverage()
    statuses = repo.source_status()
    payload = json.dumps({'coverage': coverage, 'statuses': statuses}, ensure_ascii=False)
    with repo.connection() as db:
        verify_lease(db, job)
        db.execute('''INSERT INTO coverage_snapshots(id,payload,updated_at) VALUES (1,?,?)
            ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at''',
            (payload, int(time.time())))
    return {'sources': len(coverage['sources'])}


def stored_metrics(repo):
    """Read the most recent complete coverage snapshot without scanning source document bodies."""
    with repo.connection() as db:
        row = db.execute('SELECT payload,updated_at FROM coverage_snapshots WHERE id=1').fetchone()
    if row is None:
        return ({'unique_publications': 0, 'isolated_acts': 0, 'unique_documents': 0,
                 'extracted_documents': 0, 'identified_contests': 0, 'confirmed_it_leads': 0,
                 'published_contests': 0, 'pending_review_contests': 0, 'review_reasons': {},
                 'sources': [], 'snapshot_ready': False}, [])
    payload = json.loads(row['payload'])
    return ({**payload['coverage'], 'snapshot_ready': True, 'snapshot_updated_at': row['updated_at']}, payload['statuses'])
