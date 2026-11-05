"""Coalesce public-resource refreshes without losing requests arriving during downloads."""
import json
import time
import uuid
from contextlib import nullcontext

from .ingestion_resources import store_version
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import encode, identifier, locked_row, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease
from .linked_resources import normalized_resource_url


def request_fetch(repo, resource_key, source_id, freshness_floor, force=False, connection=None):
    """Persist a refresh demand and one shared fetch task in the same transaction."""
    identifier(resource_key)
    identifier(source_id)
    if type(freshness_floor) is not int or freshness_floor < 0 or type(force) is not bool:
        raise ValueError('Invalid resource freshness request')
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + source_id], 'v2')
        state = locked_row(db, 'ingestion_resource_state', 'resource_key', resource_key)
        if not force and state['checked_at'] >= freshness_floor and state['raw_revision'] > 0:
            return state['desired_fetch']
        dirty = state['desired_fetch'] > state['completed_fetch']
        job = db.execute('SELECT state FROM worker_jobs WHERE job_key=?', ('ingestion_fetch:' + resource_key,)).fetchone()
        newer = freshness_floor > state['freshness_floor']
        ownership_changed = dirty and _retained_owner_changed(db, json.loads(state['fetch_input']))
        fresh = force or not dirty or ownership_changed or dirty and newer and job is not None and job['state'] == 'running'
        generation = state['desired_fetch'] + int(fresh)
        target = {'resource_key': resource_key, 'source_id': source_id, '_ingestion_fence': fence}
        if fresh:
            db.execute('''UPDATE ingestion_resource_state SET desired_fetch=?,freshness_floor=?,fetch_input=?
                WHERE resource_key=?''', (generation, max(freshness_floor, state['freshness_floor']), encode(target), resource_key))
        else:
            target = json.loads(state['fetch_input'])
            if newer:
                db.execute('UPDATE ingestion_resource_state SET freshness_floor=? WHERE resource_key=?', (freshness_floor, resource_key))
        _schedule_fetch(db, repo, target, fresh=fresh)
    return generation


def _retained_owner_changed(db, target):
    # This is demand coalescing, not permission: never acquire an older source's
    # route lock after the producer's source/resource locks. Execution still
    # requires the new target's current exact official proof and route receipt.
    for route, epoch in target['_ingestion_fence']['routes'].items():
        current = db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?', (route,)).fetchone()
        if current is None or current['mode'] != 'v2' or current['epoch'] != epoch:
            return True
    return False


def _schedule_fetch(db, repo, target, fresh):
    key = 'ingestion_fetch:' + target['resource_key']
    JobQueue(repo).enqueue('ingestion_fetch', key, target, transaction=db)
    if fresh:
        db.execute('''UPDATE worker_jobs SET payload=?,state='queued',attempts=0,available_at=?,
            last_error=NULL,lease_until=NULL,lease_token=NULL WHERE job_key=? AND state<>'running' ''',
            (encode(target), int(time.time()), key))


def begin_fetch(repo, job):
    """Pin the resource, request generation and ownership before network I/O."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid resource fetch job')
    key = identifier(job['payload'].get('resource_key'))
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        state = locked_row(db, 'ingestion_resource_state', 'resource_key', key)
        verify_lease(db, job)
        if state['desired_fetch'] == state['completed_fetch']:
            raise ValueError('Resource refresh is already satisfied')
        target = json.loads(state['fetch_input'])
        if target['_ingestion_fence'] != job['payload']['_ingestion_fence']:
            raise RouteChanged('Fetch request requires a different source ownership receipt')
        url = db.execute('SELECT url FROM linked_resources WHERE resource_key=?', (key,)).fetchone()['url']
        pinned = {**target, 'url': url, 'freshness_floor': state['freshness_floor']}
        execution_id = uuid.uuid4().hex
        db.execute("INSERT INTO ingestion_fetch_executions VALUES (?,?,?,?,?,?,'running',?)",
            (execution_id, key, state['desired_fetch'], job['id'], job['lease_token'], encode(pinned), int(time.time())))
    return {'id': execution_id, 'generation': state['desired_fetch'], 'input': pinned}


def complete_fetch(repo, job, execution_id, document, projection=None, policy_version=1, permission_context=None):
    """Archive the fetched version and atomically retain a newer outstanding refresh."""
    identifier(execution_id)
    encode(document)
    with transaction(repo) as db:
        execution = db.execute('SELECT * FROM ingestion_fetch_executions WHERE id=?', (execution_id,)).fetchone()
        if execution is None or execution['job_id'] != job['id'] or execution['lease_token'] != job['lease_token']:
            raise ValueError('Fetch execution does not belong to the lease')
        pinned = json.loads(execution['input'])
        guard_routes(db, job['kind'], pinned)
        if permission_context is not None:
            from .ingestion_permissions import require_fetch_permission
            require_fetch_permission(db, permission_context, execution['resource_key'], pinned['url'])
        state = locked_row(db, 'ingestion_resource_state', 'resource_key', execution['resource_key'])
        verify_lease(db, job)
        if normalized_resource_url(document.get('url')) != pinned['url']:
            raise ValueError('Fetched resource does not match its pinned public URL')
        version = store_version(db, execution['resource_key'], document, projection, policy_version)
        from .ingestion_resource_handoffs import request_handoff
        request_handoff(db, repo, execution['resource_key'], version['raw_revision'], pinned)
        now = int(time.time())
        db.execute('UPDATE ingestion_resource_state SET completed_fetch=?,checked_at=? WHERE resource_key=?',
                   (execution['generation'], now, execution['resource_key']))
        current = state['desired_fetch'] == execution['generation']
        db.execute('UPDATE ingestion_fetch_executions SET state=? WHERE id=?', ('applied' if current else 'superseded', execution_id))
        db.execute('''UPDATE worker_jobs SET state=?,payload=?,attempts=?,available_at=?,updated_at=?,
            lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?''',
            ('succeeded' if current else 'queued', state['fetch_input'], job['attempts'] if current else 0, now, now, job['id']))
    return Acknowledged('succeeded' if current else 'superseded')
