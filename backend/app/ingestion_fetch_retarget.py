"""Retarget a fenced shared fetch only to independently current official evidence."""
import time
import json

from .ingestion_edition_acquisition import require_edition_permission
from .ingestion_permissions import require_fetch_permission
from .ingestion_record_context import evidence_context
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import encode, identifier, locked_row, transaction
from .job_queue import _verify_owner


def retarget_fenced_fetch(repo, job):
    """Replace a stale fetch route without applying bytes or bypassing the current lease."""
    resource = identifier(job['payload'].get('resource_key'))
    with repo.connection() as db:
        url = db.execute('SELECT url FROM linked_resources WHERE resource_key=?', (resource,)).fetchone()
        from .ingestion_proof_search import proof_page
        if url is None:
            return False
        state = db.execute('SELECT desired_fetch,fetch_input FROM ingestion_resource_state WHERE resource_key=?', (resource,)).fetchone()
        if not _needs_retarget(db, job, state):
            return False
        page = proof_page(db, job, resource, 'retarget', dict(state))
    for kind, row in page['rows']:
        try:
            context = evidence_context(repo, row['source_id'], row['record_key'], row['record_revision'])
            if _retarget(repo, job, resource, url['url'], kind, row['id'], context):
                return True
        except (RouteChanged, ValueError, OSError):
            continue
    with transaction(repo) as db:
        from .ingestion_proof_search import finish_fetch_search
        return finish_fetch_search(db, job, page, fenced=True)


def _needs_retarget(db, job, state):
    try:
        guard_routes(db, job['kind'], job['payload'])
    except RouteChanged:
        return True
    # A completed permission search under the same owner must not alternate
    # forever between download and retarget cursors without new input.
    return json.loads(state['fetch_input'])['_ingestion_fence'] != job['payload']['_ingestion_fence']


def _retarget(repo, job, resource, url, kind, proof_id, context):
    with transaction(repo) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + context['source_id']], 'v2')
        target = {'resource_key': resource, 'source_id': context['source_id'], '_ingestion_fence': fence}
        if target == {key: value for key, value in job['payload'].items() if key != '_proof_search'}:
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
