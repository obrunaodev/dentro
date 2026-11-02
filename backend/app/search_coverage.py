"""Report completed listing checks separately from website discovery and PDF extraction."""
import json


def search_coverage(repo, definitions):
    """Summarize the latest recorded enumeration for each configured source and its actual period."""
    if not isinstance(definitions, list):
        raise ValueError('Invalid coverage sources')
    identities = {source['id'] for source in definitions}
    placeholders = ','.join('?' for _ in identities) if identities else 'NULL'
    with repo.connection() as db:
        rows = db.execute(f'''SELECT source_id,payload,checked_at,status FROM (
            SELECT m.source_id,m.payload,r.checked_at,r.status,
                ROW_NUMBER() OVER(PARTITION BY m.source_id ORDER BY r.checked_at DESC,m.run_id DESC) AS position
            FROM collection_manifests m JOIN source_runs r ON r.id=m.run_id
            WHERE m.source_id IN ({placeholders})) latest WHERE position=1''', tuple(identities))
        checks = [{'source_id': row['source_id'], 'checked_at': row['checked_at'], 'status': row['status'],
                   **{key: value for key, value in json.loads(row['payload']).items()
                      if key in ('window', 'listing_complete', 'collection_complete')}}
                  for row in rows if row['source_id'] in identities]
    return {'configured': len(identities), 'checked': len(checks), 'unchecked': len(identities) - len(checks),
            'listing_complete': sum(check['listing_complete'] for check in checks),
            'failed': sum(check['status'] == 'failed' for check in checks), 'checks': checks,
            'national_coverage_verified': False}


def discovery_health(repo):
    """Expose discovery retries and rate limits without presenting known URLs as complete coverage."""
    with repo.connection() as db:
        statuses = [dict(row) for row in db.execute('SELECT status,COUNT(*) AS targets FROM discovery_targets GROUP BY status')]
        providers = [dict(row) for row in db.execute('''SELECT provider_key,next_allowed_at,last_status,last_error
            FROM discovery_provider_state ORDER BY provider_key''')]
    return {'targets': statuses, 'providers': providers, 'national_coverage_verified': False}
