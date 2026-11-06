"""Refresh owned current-concurso files after a bounded source listing cycle."""
import json
import time
from datetime import datetime

from .ingestion_fetch import request_fetch
from .ingestion_inventory import TERMINAL
from .ingestion_permissions import _current_grant
from .ingestion_record_context import evidence_context
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import encode, identifier, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease


def request_source_refresh(db, repo, source, started, fence, force=False):
    """Coalesce one source's completed listing into a bounded current-file refresh."""
    identifier(source)
    if not isinstance(started, str) or type(force) is not bool or not isinstance(fence, dict):
        raise ValueError('Invalid source resource refresh')
    clock = datetime.fromisoformat(started)
    if clock.tzinfo is None:
        raise ValueError('Resource refresh requires a timezone-aware source check')
    target = {'source_id': source, 'floor': int(clock.timestamp()), 'force': force, '_ingestion_fence': fence}
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    db.execute('''INSERT INTO ingestion_resource_refresh_scans VALUES (?,0,0,0,0,0,'','{}')
        ON CONFLICT DO NOTHING''', (source,))
    row = db.execute('SELECT * FROM ingestion_resource_refresh_scans WHERE source_id=?' + suffix, (source,)).fetchone()
    generation = row['desired_generation'] + 1
    pending = row['desired_generation'] > row['applied_generation']
    db.execute('''UPDATE ingestion_resource_refresh_scans SET desired_generation=?,payload=?,
        active_generation=?,active_floor=?,active_force=?,cursor=? WHERE source_id=?''',
        (generation, encode(target), row['active_generation'] if pending else generation,
         row['active_floor'] if pending else target['floor'], row['active_force'] if pending else int(force),
         row['cursor'] if pending else '', source))
    queue_payload = {'source_id': source, '_ingestion_fence': fence}
    JobQueue(repo).enqueue('ingestion_resource_refresh', 'source_resource_refresh:' + source, queue_payload, transaction=db)
    db.execute('''UPDATE worker_jobs SET state='queued',payload=?,attempts=CASE WHEN state='dead' THEN 0 ELSE attempts END,
        available_at=?,updated_at=?,last_error=NULL WHERE job_key=? AND state IN ('dead','queued') ''',
        (encode(queue_payload), int(time.time()), int(time.time()), 'source_resource_refresh:' + source))


def repair_source_refreshes(repo, source_ids, limit=100):
    """Recover missing handoffs for selected sources without reviving exhausted attempts."""
    if not isinstance(source_ids, (list, set, tuple)) or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid source refresh repair batch')
    sources = sorted({identifier(source) for source in source_ids})
    jobs = []
    for offset in range(0, len(sources), 500):
        batch = sources[offset:offset + 500]
        with repo.connection() as db:
            rows = db.execute('''SELECT scan.source_id,scan.payload FROM ingestion_resource_refresh_scans scan
                LEFT JOIN worker_jobs job ON job.job_key='source_resource_refresh:' || scan.source_id
                WHERE scan.desired_generation>scan.applied_generation AND scan.source_id IN ('''
                + ','.join('?' for _ in batch) + ") AND (job.state IS NULL OR job.state IN ('succeeded','cancelled')) ORDER BY scan.source_id LIMIT ?",
                (*batch, limit - len(jobs))).fetchall()
        for row in rows:
            target = json.loads(row['payload'])
            try:
                with transaction(repo) as db:
                    fence = capture_routes(db, ['shared-resources', 'source:' + row['source_id']], 'v2')
                    if fence != target['_ingestion_fence']:
                        continue
                    payload = {'source_id': row['source_id'], '_ingestion_fence': fence}
                    job = JobQueue(repo).enqueue('ingestion_resource_refresh', 'source_resource_refresh:' + row['source_id'], payload, transaction=db)
                    if job is not None:
                        jobs.append(job)
            except RouteChanged:
                continue
        if len(jobs) >= limit:
            break
    return jobs


def refresh_source_resources(repo, job):
    """Request at most sixteen distinct resource checks and checkpoint their source cursor."""
    source = identifier(job['payload'].get('source_id'))
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        row = db.execute('SELECT * FROM ingestion_resource_refresh_scans WHERE source_id=?', (source,)).fetchone()
        verify_lease(db, job)
        if row is None or row['active_generation'] <= row['applied_generation']:
            raise ValueError('Source resource refresh has no pending generation')
        snapshot = dict(row)
        resources = [value['resource_key'] for value in db.execute('''SELECT resource_key FROM ingestion_resource_grants
            WHERE source_id=? AND active=1 AND resource_key>? GROUP BY resource_key ORDER BY resource_key LIMIT 16''',
            (source, row['cursor'])).fetchall()]
    for resource in resources:
        if not _refresh_resource(repo, job, snapshot, resource):
            return Acknowledged('continued')
    return _finish_batch(repo, job, snapshot, resources)


def _refresh_resource(repo, job, scan, resource):
    source = scan['source_id']
    with repo.connection() as db:
        seen = db.execute('''SELECT 1 FROM ingestion_resource_refresh_seen
            WHERE source_id=? AND generation=? AND resource_key=?''', (source, scan['active_generation'], resource)).fetchone()
        from .ingestion_proof_search import proof_page
        page = proof_page(db, job, resource, 'refresh', {'generation': scan['active_generation'],
            'floor': scan['active_floor'], 'force': scan['active_force'], 'fence': job['payload']['_ingestion_fence']},
            source=source, editions=False)
    if seen:
        return True
    eligible, verified = False, page['state']['verified']
    for _, grant in page['rows']:
        try:
            context = evidence_context(repo, source, grant['record_key'], grant['record_revision'])
            with transaction(repo) as db:
                guard_routes(db, job['kind'], job['payload'])
                proof = json.loads(grant['payload'])
                permission = {'ownership': grant['method']}
                if grant['method'] == 'isolated_act':
                    permission['unit_locator'] = proof['evidence']['unit_locator']
                if not _current_grant(db, grant, permission):
                    continue
                verified = True
                page['state']['verified'] = True
                workspace = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (grant['workspace_id'],)).fetchone()
                item = json.loads(workspace['payload'])
                if item['status'] in TERMINAL or item.get('catalog_decision', {}).get('inclusion') == 'excluded':
                    from .ingestion_work_policy import document_work_scope
                    if ('linked_act' not in proof['evidence'] or document_work_scope(
                            db, item, proof['url'], grant['unit_key']) != 'legal_update'):
                        continue
                eligible = True
                request_fetch(repo, resource, source, scan['active_floor'], force=bool(scan['active_force']), connection=db)
                _record_result(db, job, scan, resource, 'requested', None)
                return True
        except (RouteChanged, ValueError, OSError):
            continue
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        from .ingestion_proof_search import continue_proof_search
        if continue_proof_search(db, job, page):
            return False
        reason = None if verified else 'current_permission_unavailable'
        _record_result(db, job, scan, resource, 'not_current' if verified and not eligible else 'blocked', reason)
    return True


def _record_result(db, job, scan, resource, outcome, reason):
    verify_lease(db, job)
    db.execute('INSERT INTO ingestion_resource_refresh_seen VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
               (scan['source_id'], scan['active_generation'], resource, outcome))
    if reason is None:
        db.execute('DELETE FROM ingestion_resource_refresh_gaps WHERE source_id=? AND resource_key=?', (scan['source_id'], resource))
    else:
        db.execute('''INSERT INTO ingestion_resource_refresh_gaps VALUES (?,?,?,?) ON CONFLICT(source_id,resource_key)
            DO UPDATE SET reason=excluded.reason,updated_at=excluded.updated_at''',
            (scan['source_id'], resource, reason, int(time.time())))


def _finish_batch(repo, job, snapshot, resources):
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        current = db.execute('SELECT * FROM ingestion_resource_refresh_scans WHERE source_id=?' + suffix,
                             (snapshot['source_id'],)).fetchone()
        if current['active_generation'] != snapshot['active_generation'] or current['cursor'] != snapshot['cursor']:
            raise RouteChanged('Source resource refresh cursor changed')
        verify_lease(db, job)
        more = len(resources) == 16
        newer = not more and current['desired_generation'] > current['active_generation']
        target = json.loads(current['payload'])
        applied = current['applied_generation'] if more else current['active_generation']
        active = current['desired_generation'] if newer else current['active_generation']
        db.execute('''UPDATE ingestion_resource_refresh_scans SET applied_generation=?,active_generation=?,active_floor=?,
            active_force=?,cursor=? WHERE source_id=?''',
            (applied, active, target['floor'] if newer else current['active_floor'], int(target['force']) if newer else current['active_force'],
             resources[-1] if more else '', snapshot['source_id']))
        db.execute('''UPDATE worker_jobs SET state=?,payload=?,attempts=0,available_at=?,updated_at=?,
            lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?''',
            ('queued' if more or newer else 'succeeded', encode({'source_id': snapshot['source_id'], '_ingestion_fence': target['_ingestion_fence']}),
             int(time.time()), int(time.time()), job['id']))
    return Acknowledged('continued' if more or newer else 'resource_refresh_scheduled')
