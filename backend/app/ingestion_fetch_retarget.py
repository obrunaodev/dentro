"""Retarget a fenced shared fetch only to independently current official evidence."""
import time

from .ingestion_edition_acquisition import require_edition_permission
from .ingestion_permissions import require_fetch_permission
from .ingestion_record_context import evidence_context
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import encode, identifier, locked_row, transaction
from .job_queue import _verify_owner


def retarget_fenced_fetch(repo, job):
    """Replace a stale fetch route without applying bytes or bypassing the current lease."""
    resource = identifier(job['payload'].get('resource_key'))
    with repo.connection() as db:
        url = db.execute('SELECT url FROM linked_resources WHERE resource_key=?', (resource,)).fetchone()
        grants = db.execute('''SELECT id,source_id,record_key,record_revision FROM ingestion_resource_grants
            WHERE resource_key=? AND active=1 ORDER BY id LIMIT 32''', (resource,)).fetchall()
        editions = db.execute('''SELECT id,source_id,record_key,record_revision FROM ingestion_edition_requests
            WHERE resource_key=? ORDER BY id LIMIT 32''', (resource,)).fetchall()
    if url is None:
        return False
    for kind, rows in (('grant', grants), ('edition', editions)):
        for row in rows:
            try:
                context = evidence_context(repo, row['source_id'], row['record_key'], row['record_revision'])
                if _retarget(repo, job, resource, url['url'], kind, row['id'], context):
                    return True
            except (RouteChanged, ValueError, OSError):
                continue
    return False


def _retarget(repo, job, resource, url, kind, proof_id, context):
    with transaction(repo) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + context['source_id']], 'v2')
        target = {'resource_key': resource, 'source_id': context['source_id'], '_ingestion_fence': fence}
        if target == job['payload']:
            return False
        context = {**context, 'permission_fence': fence}
        if kind == 'grant':
            require_fetch_permission(db, {**context, 'grant_id': proof_id}, resource, url)
        else:
            require_edition_permission(db, {**context, 'edition_request_id': proof_id}, resource, url)
        state = locked_row(db, 'ingestion_resource_state', 'resource_key', resource)
        _verify_owner(db, job)
        if state['desired_fetch'] <= state['completed_fetch']:
            return False
        db.execute('UPDATE ingestion_resource_state SET fetch_input=? WHERE resource_key=?', (encode(target), resource))
        db.execute("UPDATE ingestion_fetch_executions SET state='superseded' WHERE job_id=? AND lease_token=? AND state='running'",
                   (job['id'], job['lease_token']))
        db.execute('''UPDATE worker_jobs SET state='queued',payload=?,attempts=0,available_at=?,updated_at=?,
            lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?''',
            (encode(target), int(time.time()), int(time.time()), job['id']))
    return True
