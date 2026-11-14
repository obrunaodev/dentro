"""Reconcile one canonical concurso/resource association with a single durable task."""
import json
import time
import uuid
from contextlib import nullcontext

from .ingestion_resources import immutable_input
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import canonical_workspace, encode, identifier, identity, locked_row, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease


def request_association(repo, workspace_id, resource_key, unit_key, context, provenance, source_id, connection=None):
    """Coalesce effective evidence changes while retaining every independent provenance edge."""
    for value in (workspace_id, resource_key, unit_key, source_id):
        identifier(value)
    encode(context)
    if not context or context.get('ownership') not in ('container', 'isolated_act', 'document_identity'):
        raise ValueError('Association needs positive ownership evidence')
    edges = [provenance] if isinstance(provenance, dict) else provenance
    if not isinstance(edges, list) or not 1 <= len(edges) <= 10000:
        raise ValueError('Association provenance requires between 1 and 10000 evidence edges')
    proofs = [(identity(edge), encode(edge)) for edge in edges]
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        fence = capture_routes(db, ['shared-resources', 'source:' + source_id], 'v2')
        canonical = canonical_workspace(db, workspace_id)
        _permission_subject(context, canonical, resource_key, unit_key)
        resource = locked_row(db, 'ingestion_resource_state', 'resource_key', resource_key)
        pinned = immutable_input(db, resource_key, resource['semantic_generation'])
        association_id = identity({'workspace': canonical, 'resource': resource_key, 'unit': unit_key})
        now = int(time.time())
        db.execute('''INSERT INTO contest_resources
            (id,workspace_id,resource_key,unit_key,desired_input,input_fingerprint,state,updated_at)
            VALUES (?,?,?,?,?,?,'idle',?) ON CONFLICT DO NOTHING''',
            (association_id, canonical, resource_key, unit_key, '{}', '', now))
        current = locked_row(db, 'contest_resources', 'id', association_id)
        previous = json.loads(current['desired_input'])
        prior_context = previous.get('context', {})
        if (previous.get('semantic_generation') == resource['semantic_generation']
                and 'semantic_layout' in prior_context and 'semantic_layout' not in context
                and {key: value for key, value in prior_context.items() if key != 'semantic_layout'} == context):
            context = {**context, 'semantic_layout': prior_context['semantic_layout']}
        effective = {'semantic_generation': resource['semantic_generation'], 'context': context}
        target = {**effective, 'raw_revision': pinned['raw_revision'], 'source_id': source_id, '_ingestion_fence': fence}

        db.executemany('INSERT INTO resource_provenance VALUES (?,?,?) ON CONFLICT DO NOTHING',
                       [(association_id, edge_key, proof) for edge_key, proof in proofs])
        if current['input_fingerprint'] != identity(effective):
            db.execute('''UPDATE contest_resources SET desired_generation=desired_generation+1,desired_input=?,
                input_fingerprint=?,state=CASE WHEN state='running' THEN state ELSE 'ready' END,
                attempts=0,reason=NULL,updated_at=? WHERE id=?''', (encode(target), identity(effective), now, association_id))
            _schedule(db, repo, association_id, target, fresh=True)
            db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
                ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''', (canonical,))
    return association_id


def _schedule(db, repo, association_id, target, fresh=False):
    key = 'contest_resource:' + association_id
    payload = {'association_id': association_id, 'source_id': target['source_id'], '_ingestion_fence': target['_ingestion_fence']}
    queue = JobQueue(repo)
    queue.enqueue('ingestion_reconcile', key, payload, transaction=db)
    if fresh:
        # Keep the running lease pinned. Queued/dead work can target the new generation immediately.
        db.execute('''UPDATE worker_jobs SET kind='ingestion_reconcile',state='queued',payload=?,attempts=0,available_at=?,
            last_error=NULL,lease_token=NULL,lease_until=NULL WHERE job_key=? AND state<>'running' ''',
            (encode(payload), int(time.time()), key))


def lock_association(db, association_id):
    """Lock the canonical workspace, resource and association before any queue job row."""
    row = db.execute('SELECT workspace_id,resource_key FROM contest_resources WHERE id=?', (association_id,)).fetchone()
    if row is None:
        raise ValueError('Unknown concurso/resource association')
    canonical = canonical_workspace(db, row['workspace_id'])
    if canonical != row['workspace_id']:
        from .ingestion_routes import RouteChanged
        raise RouteChanged('Association belongs to a superseded workspace alias')
    workspace = locked_row(db, 'contest_workspaces', 'id', canonical)
    if workspace['processing_state'] == 'merging':
        from .ingestion_routes import RouteChanged
        raise RouteChanged('Workspace identity merge must finish before reconciliation')
    locked_row(db, 'ingestion_resource_state', 'resource_key', row['resource_key'])
    return locked_row(db, 'contest_resources', 'id', association_id)


def begin_association(repo, job, connection=None):
    """Pin one generation and immutable input under the current queue and route ownership."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid association job')
    association_id = identifier(job['payload'].get('association_id'))
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        guard_routes(db, job['kind'], job['payload'])
        _require_association_permission(db, association_id)
        association = lock_association(db, association_id)
        verify_lease(db, job)
        if association['state'] in ('failed', 'suppressed', 'waiting') or association['attempts'] >= association['max_attempts']:
            raise ValueError('Association is not ready for execution')
        if association['desired_generation'] == association['applied_generation']:
            raise ValueError('Association is already applied')
        target = json.loads(association['desired_input'])
        if target['_ingestion_fence'] != job['payload']['_ingestion_fence']:
            from .ingestion_routes import RouteChanged
            raise RouteChanged('Pending generation needs a different source ownership receipt')
        pinned = immutable_input(db, association['resource_key'], target['semantic_generation'])
        execution_id = uuid.uuid4().hex
        db.execute('INSERT INTO ingestion_executions VALUES (?,?,?,?,?,?,?,\'running\',?)',
            (execution_id, association_id, association['desired_generation'], job['id'], job['lease_token'],
             encode({**target, **pinned}), encode(target['_ingestion_fence']), int(time.time())))
        db.execute("UPDATE contest_resources SET state='running',attempts=attempts+1 WHERE id=?", (association_id,))
    return {'id': execution_id, 'generation': association['desired_generation'], 'input': {**target, **pinned}}


def complete_association(repo, job, execution_id, result, connection=None):
    """Commit current facts and acknowledgement together, or preserve one newer continuation."""
    identifier(execution_id)
    encoded = encode(result)
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        execution, association = execution_context(db, job, execution_id)
        current = (execution['generation'] == association['desired_generation']
                   and association['state'] not in ('waiting', 'suppressed', 'failed'))
        if current:
            _apply_result(db, association, execution, encoded, repo)
        db.execute('UPDATE ingestion_executions SET state=? WHERE id=?', ('applied' if current else 'superseded', execution_id))
        _acknowledge(db, job, association, current)
    return Acknowledged('succeeded' if current else 'superseded')


def execution_context(db, job, execution_id):
    """Lock and recheck a pinned execution before atomically retaining its stage artifacts."""
    execution = db.execute('SELECT * FROM ingestion_executions WHERE id=?', (execution_id,)).fetchone()
    if execution is None or execution['job_id'] != job['id'] or execution['lease_token'] != job['lease_token']:
        raise ValueError('Execution does not belong to the job lease')
    guard_routes(db, job['kind'], {'_ingestion_fence': json.loads(execution['routes'])})
    from .ingestion_permissions import require_resource_permission
    require_resource_permission(db, json.loads(execution['input']))
    association = lock_association(db, execution['association_id'])
    verify_lease(db, job)
    return execution, association


def _require_association_permission(db, association_id):
    from .ingestion_permissions import require_resource_permission
    row = db.execute('SELECT desired_input,workspace_id,resource_key,unit_key FROM contest_resources WHERE id=?', (association_id,)).fetchone()
    if row is None:
        raise ValueError('Unknown concurso/resource association')
    target = json.loads(row['desired_input'])
    _permission_subject(target['context'], row['workspace_id'], row['resource_key'], row['unit_key'])
    require_resource_permission(db, target)


def _permission_subject(context, workspace, resource, unit):
    permission = context.get('permission', {})
    if 'workspace_id' in permission and permission != {'workspace_id': workspace, 'resource_key': resource, 'unit_key': unit}:
        raise ValueError('Permission belongs to another concurso/resource unit')


def fail_association(repo, job, execution_id, reason):
    """Retry only the failed generation and stop when its bounded allowance is spent."""
    identifier(execution_id)
    if not isinstance(reason, str) or not reason or len(reason) > 1000:
        raise ValueError('Invalid association failure reason')
    with transaction(repo) as db:
        execution, association = execution_context(db, job, execution_id)
        if execution['generation'] != association['desired_generation']:
            db.execute("UPDATE ingestion_executions SET state='superseded' WHERE id=?", (execution_id,))
            _acknowledge(db, job, association, False)
            return Acknowledged('superseded')
        exhausted = association['attempts'] >= association['max_attempts'] or job['attempts'] >= job['max_attempts']
        state = 'failed' if exhausted else 'ready'
        delay = min(3600, 30 * 2 ** (association['attempts'] - 1))
        now = int(time.time())
        db.execute('UPDATE contest_resources SET state=?,reason=?,updated_at=? WHERE id=?', (state, reason, now, association['id']))
        db.execute("UPDATE ingestion_executions SET state='failed' WHERE id=?", (execution_id,))
        db.execute('''UPDATE worker_jobs SET state=?,available_at=?,lease_token=NULL,lease_until=NULL,
            last_error=?,updated_at=? WHERE id=?''', ('dead' if exhausted else 'queued', now + delay, reason, now, job['id']))
    return Acknowledged('failed' if exhausted else 'retry')


def continue_association(repo, job, execution_id, next_kind, reason=None, connection=None):
    """Acknowledge a retained page checkpoint without marking the whole input applied."""
    if next_kind not in ('ingestion_reconcile', 'ingestion_layout', 'ingestion_ocr') or reason is not None and not isinstance(reason, str):
        raise ValueError('Invalid finite extraction continuation')
    with transaction(repo) if connection is None else nullcontext(connection) as db:
        execution, association = execution_context(db, job, execution_id)
        if execution['generation'] != association['desired_generation'] or association['state'] != 'running':
            db.execute("UPDATE ingestion_executions SET state='superseded' WHERE id=?", (execution_id,))
            _acknowledge(db, job, association, False)
            return Acknowledged('superseded')
        # Applied here means this execution's page cache committed; the association stays dirty.
        db.execute("UPDATE ingestion_executions SET state='applied' WHERE id=?", (execution_id,))
        db.execute('UPDATE contest_resources SET state=?,attempts=0,reason=?,updated_at=? WHERE id=?',
            ('waiting' if reason is not None else 'ready', reason, int(time.time()), association['id']))
        db.execute('''UPDATE worker_jobs SET kind=?,state=?,attempts=0,lease_token=NULL,lease_until=NULL,
            last_error=?,available_at=?,updated_at=? WHERE id=?''',
            (next_kind, 'cancelled' if reason is not None else 'queued', reason, int(time.time()), int(time.time()), job['id']))
        db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
            ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''',
            (association['workspace_id'],))
        from .ingestion_facts import request_page_facts
        request_page_facts(db, repo, association)
    return Acknowledged('waiting' if reason is not None else 'checkpointed')


def _apply_result(db, association, execution, result, repo):
    db.execute('INSERT INTO ingestion_applications VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
               (association['id'], execution['generation'], result, int(time.time())))
    db.execute("""UPDATE contest_resources SET result=?,applied_generation=?,state='idle',reason=NULL,updated_at=? WHERE id=?""",
               (result, execution['generation'], int(time.time()), association['id']))
    db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
        ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''',
        (association['workspace_id'],))
    from .ingestion_facts import request_page_facts
    request_page_facts(db, repo, association)


def _acknowledge(db, job, association, current):
    if current:
        db.execute("""UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,last_error=NULL,
            updated_at=? WHERE id=?""", (int(time.time()), job['id']))
    elif association['state'] in ('waiting', 'suppressed', 'failed'):
        db.execute("""UPDATE worker_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,
            last_error='Desired association is not runnable',updated_at=? WHERE id=?""", (int(time.time()), job['id']))
    else:
        target = json.loads(association['desired_input'])
        payload = {'association_id': association['id'], 'source_id': target['source_id'], '_ingestion_fence': target['_ingestion_fence']}
        db.execute("UPDATE contest_resources SET state='ready' WHERE id=?", (association['id'],))
        db.execute("""UPDATE worker_jobs SET kind='ingestion_reconcile',state='queued',payload=?,attempts=0,available_at=?,updated_at=?,
            lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?""",
            (encode(payload), int(time.time()), int(time.time()), job['id']))


def repair_association_jobs(repo, limit=100, source_ids=None):
    """Recover missing handoffs only for actionable dirty associations, never exhausted work."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid association repair batch')
    if source_ids is not None:
        if not isinstance(source_ids, (list, set, tuple)):
            raise ValueError('Invalid association repair sources')
        sources = sorted({identifier(source) for source in source_ids})
        if not sources:
            return 0
        from .ingestion_repair_cursor import association_repair_batch
        rows = association_repair_batch(repo, sources, limit)
    else:
        with repo.connection() as db:
            rows = db.execute('''SELECT c.id,c.desired_input,j.state AS job_state FROM contest_resources c
                LEFT JOIN worker_jobs j ON j.job_key='contest_resource:' || c.id
                WHERE (c.state IN ('ready','running') OR c.state='waiting' AND c.reason IN ('waiting_page_validation','waiting_agent_verification')) AND c.desired_generation>c.applied_generation
                AND (j.state IS NULL OR j.state IN ('succeeded','cancelled','dead'))
                ORDER BY c.updated_at,c.id LIMIT ?''', (limit,)).fetchall()
    for row in rows:
        try:
            with transaction(repo) as db:
                target = json.loads(row['desired_input'])
                if source_ids is not None:
                    from .ingestion_permissions import require_resource_permission
                    permission = target.get('context', {}).get('permission')
                    if not isinstance(permission, dict) or not all(key in permission for key in ('workspace_id', 'resource_key', 'unit_key')):
                        continue
                    target = {**target, '_ingestion_fence': capture_routes(db,
                        ['shared-resources', 'source:' + target['source_id']], 'v2')}
                    require_resource_permission(db, target)
                else:
                    guard_routes(db, 'ingestion_reconcile', target)
                current = lock_association(db, row['id'])
                # An authenticated cutover must finish its stricter input/origin checks first.
                if _cutover_owns_generation(db,repo,current):
                    continue
                if source_ids is not None and permission != {'workspace_id': current['workspace_id'], 'resource_key': current['resource_key'], 'unit_key': current['unit_key']}:
                    continue
                if current['desired_input'] != row['desired_input']:
                    continue
                if current['state']=='waiting' and current['reason'] in ('waiting_page_validation','waiting_agent_verification'):
                    from .ingestion_page_plan import page_plan
                    pinned=immutable_input(db,current['resource_key'],target['semantic_generation'])
                    from .ingestion_semantic_layout import semantic_pages
                    plan=page_plan(db,pinned['document']['sha256'],semantic_pages(target['context']))
                    if plan['stage']=='waiting':
                        from .ingestion_resource_model import schedule_resource_model
                        if schedule_resource_model(db,repo,current,{**target,**pinned}) is not None:
                            continue
                        from .page_validation_ingress import association_validation_context,cached_cpu_candidates
                        context=association_validation_context(db,{**target,**pinned})
                        policy=plan.get('validation_policy_id')
                        if policy is None or not cached_cpu_candidates(db,repo,pinned['document']['sha256'],context,policy):
                            continue
                    db.execute("UPDATE contest_resources SET state='ready',reason=NULL WHERE id=?",(current['id'],))
                    current={**dict(current),'state':'ready','reason':None}
                suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
                queued = db.execute('SELECT * FROM worker_jobs WHERE job_key=?' + suffix,
                                    ('contest_resource:' + row['id'],)).fetchone()
                if queued is not None and queued['state'] in ('queued', 'running'):
                    continue
                if queued is not None and (queued['state'] == 'dead' or queued['attempts'] >= queued['max_attempts']):
                    db.execute("UPDATE contest_resources SET state='failed',reason='Queue execution allowance exhausted' WHERE id=?", (row['id'],))
                elif current['state'] in ('ready', 'running') and current['attempts'] < current['max_attempts']:
                    # Ownership may change without new semantic input. Retarget only after
                    # current proof validation; preserve generations and failure allowances.
                    db.execute("UPDATE contest_resources SET state='ready',desired_input=? WHERE id=?", (encode(target), row['id']))
                    recover_handoff(db,repo,row['id'],target,queued)
        except RouteChanged:
            continue
    return len(rows)


def _cutover_owns_generation(db,repo,association):
    generation='CAST('+repo._json_field(db,'payload','generation')+' AS BIGINT)'
    fingerprint=repo._json_field(db,'payload','input_fingerprint')
    pending=db.execute("SELECT 1 FROM ingestion_destination_continuity WHERE association_id=? AND state<>'bound' AND "+
        generation+'=? AND '+fingerprint+'=? LIMIT 1',
        (association['id'],association['desired_generation'],association['input_fingerprint'])).fetchone()
    if pending is None:return False
    # Another independently authorized origin may already have rebound this same input.
    # A failed origin must not suppress recovery of that current executable association.
    try:
        guard_routes(db,'ingestion_reconcile',json.loads(association['desired_input']))
    except RouteChanged:
        return True
    return False


def recover_handoff(db,repo,association_id,target,job):
    """Rebind existing queue work without replenishing its allowance or shortening backoff."""
    identifier(association_id);encode(target)
    if job is None:
        _schedule(db,repo,association_id,target)
        return
    if job['job_key']!='contest_resource:'+association_id:
        raise ValueError('Queue handoff belongs to another association')
    if job['state']=='dead':raise RouteChanged('Queue handoff is dead')
    if job['attempts']>=job['max_attempts']:raise RouteChanged('Queue execution allowance exhausted')
    if job['state'] not in ('queued','cancelled','succeeded'):
        raise RouteChanged('Queue handoff still belongs to a live worker')
    payload={'association_id':association_id,'source_id':target['source_id'],'_ingestion_fence':target['_ingestion_fence']}
    guard_routes(db,'ingestion_reconcile',payload)
    # Route changes are execution metadata, not new evidence or a fresh retry budget.
    db.execute("""UPDATE worker_jobs SET kind='ingestion_reconcile',state='queued',payload=?,
        lease_token=NULL,lease_until=NULL,last_error=NULL,updated_at=? WHERE id=?""",
        (encode(payload),int(time.time()),job['id']))
