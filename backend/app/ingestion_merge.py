"""Consolidate processing only after business evidence proves the same concurso edition."""
import json
import time

from .ingestion_resources import immutable_input
from .ingestion_routes import RouteChanged, _lock_routes, capture_routes, guard_routes
from .ingestion_storage import (encode, identifier, identity, locked_row, try_lock_admission_pool,
                                lock_workspace_plan, transaction, workspace_plan)
from .ingestion_work import _schedule
from .job_queue import Acknowledged, verify_lease
from .notice_details import canonical_notice_id


def merge_workspaces(repo, alias_id, canonical_id, proof, job=None):
    """Merge an already-confirmed identity without preserving duplicate executable associations."""
    identifier(alias_id)
    identifier(canonical_id)
    if (not isinstance(proof, dict) or not isinstance(proof.get('method'), str) or not proof['method'].strip()
            or not isinstance(proof.get('citations'), list) or not proof['citations']):
        raise ValueError('Identity merge requires its verified business evidence')
    encoded = encode(proof)
    with transaction(repo) as db:
        capture_routes(db, ['shared-resources'], 'v2')
        plan = workspace_plan(db, [alias_id, canonical_id])
        canonical = plan['roots'][canonical_id]
        alias = alias_id if plan['roots'][alias_id] == canonical else plan['roots'][alias_id]
        if alias == canonical:
            return {'merged': True, 'canonical_id': canonical}
        associations = _association_rows(db, alias, canonical)
        routes = ['source:' + json.loads(row['desired_input'])['source_id'] for row in associations]
        if job is not None:
            from .ingestion_routes import job_route_ids
            routes.extend(job_route_ids(job['kind'], job['payload']))
        _lock_routes(db, sorted(set(routes)))
        if job is not None:
            guard_routes(db, job['kind'], job['payload'])
        records = _discovery_record_keys(db, alias, canonical, lock=True)
        try_lock_admission_pool(db)
        if records != _discovery_record_keys(db, alias, canonical):
            raise ValueError('Workspace records changed; retry identity merge')
        if hasattr(db, 'raw'):
            db.execute("SELECT id FROM ingestion_subjects WHERE kind='workspace' AND reference_id IN (?,?) ORDER BY id FOR UPDATE",
                       (alias, canonical)).fetchall()
        lock_workspace_plan(db, plan)
        old = locked_row(db, 'contest_workspaces', 'id', alias)
        target = locked_row(db, 'contest_workspaces', 'id', canonical)
        if not _same_edition(json.loads(old['payload']), json.loads(target['payload'])):
            key = identity({'left': alias, 'right': canonical, 'proof': proof})
            db.execute('INSERT INTO workspace_identity_conflicts VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING',
                       (key, alias, canonical, encoded, int(time.time())))
            return _finish_merge(db, job, {'merged': False, 'conflict': key})
        resources, locked = _lock_associations(db, alias, canonical, associations)
        linked = db.execute('SELECT 1 FROM workspace_record_links WHERE workspace_id=? LIMIT 1', (alias,)).fetchone()
        if old['canonical_id'] == canonical and linked is None and not any(
                row['workspace_id'] == alias and row['state'] != 'suppressed' for row in locked):
            return _finish_merge(db, job, {'merged': True, 'canonical_id': canonical})
        _lock_jobs(db, canonical, locked)
        _consolidate(db, repo, alias, canonical, locked, resources, json.loads(target['payload']))
        _redirect_workspace(db, alias, canonical, encoded)
        from .ingestion_replay_guard import pending_replay_workspaces
        if pending_replay_workspaces(repo, [canonical], connection=db, paused_only=True):
            # The paused-source mask now covers the canonical identity too.
            # A new raw snapshot must replace any earlier unmasked one.
            db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1')
            db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
        return _finish_merge(db, job, {'merged': True, 'canonical_id': canonical})


def _same_edition(left, right):
    if any(value.get('identity_state') != 'confirmed' or value.get('kind') == 'authorization' for value in (left, right)):
        return False
    institution = left.get('institution_id')
    notice = canonical_notice_id(left.get('notice_id'))
    return isinstance(institution, str) and bool(institution) and institution == right.get('institution_id') and notice is not None and notice == canonical_notice_id(right.get('notice_id'))


def _association_rows(db, alias, canonical, lock=False):
    suffix = ' FOR UPDATE' if lock and hasattr(db, 'raw') else ''
    return [dict(row) for row in db.execute('''SELECT id,workspace_id,resource_key,unit_key,desired_generation,
        applied_generation,desired_input,input_fingerprint,state,attempts,max_attempts FROM contest_resources
        WHERE workspace_id IN (?,?) ORDER BY id''' + suffix, (alias, canonical))]


def _discovery_record_keys(db, alias, canonical, lock=False):
    # Admission and permission checks lock records before workspaces. The pool
    # then freezes new bindings; a changed plan must retry without locking its
    # new records after the pool and reversing that order.
    suffix = ' FOR UPDATE' if lock and hasattr(db, 'raw') else ''
    return [(row['source_id'], row['record_key']) for row in db.execute('''SELECT source_id,record_key
        FROM discovery_records WHERE workspace_id IN (?,?) ORDER BY source_id,record_key''' + suffix,
        (alias, canonical))]


def _lock_associations(db, alias, canonical, planned):
    resources = {key: locked_row(db, 'ingestion_resource_state', 'resource_key', key)
                 for key in sorted({row['resource_key'] for row in planned})}
    current = _association_rows(db, alias, canonical, lock=True)
    if [(row['id'], row['desired_input']) for row in current] != [(row['id'], row['desired_input']) for row in planned]:
        raise ValueError('Association inputs changed; retry identity merge')
    return resources, current


def _lock_jobs(db, canonical, rows):
    ids = {row['id'] for row in rows}
    ids.update(identity({'workspace': canonical, 'resource': row['resource_key'], 'unit': row['unit_key']}) for row in rows)
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    for key in sorted(ids):
        db.execute('SELECT id FROM worker_jobs WHERE job_key=?' + suffix, ('contest_resource:' + key,)).fetchone()


def _consolidate(db, repo, alias, canonical, rows, resources, workspace):
    groups = {}
    for row in rows:
        groups.setdefault((row['resource_key'], row['unit_key']), []).append(row)
    for (resource, unit), members in sorted(groups.items()):
        current = next((row for row in members if row['workspace_id'] == canonical), None)
        representative = current if current is not None else members[0]
        target, fingerprint, reason = _merged_input(db, representative, resources[resource], workspace, canonical)
        key = identity({'workspace': canonical, 'resource': resource, 'unit': unit})
        fresh = current is None or current['input_fingerprint'] != fingerprint
        _prepare_canonical_association(db, key, canonical, resource, unit, current, target, fingerprint, reason, fresh)
        for row in members:
            if row['workspace_id'] == alias:
                _retire_alias_association(db, row['id'], key)
        if reason is None and (current is None or current['state'] in ('ready', 'running') or fresh):
            if current is None or fresh or current['desired_generation'] > current['applied_generation']:
                _schedule(db, repo, key, target, fresh=fresh)


def _merged_input(db, association, resource, workspace, canonical):
    previous = json.loads(association['desired_input'])
    context = {**previous['context'], 'institution': workspace['institution_id'], 'notice_id': canonical_notice_id(workspace['notice_id'])}
    if 'workspace_id' in context.get('permission', {}):
        context['permission'] = {**context['permission'], 'workspace_id': canonical}
    pinned = immutable_input(db, association['resource_key'], resource['semantic_generation'])
    reason = None
    if previous['context'].get('institution') not in (None, workspace['institution_id']):
        reason = 'ownership_requires_requalification'
    previous_notice = canonical_notice_id(previous['context'].get('notice_id'))
    if previous_notice is not None and previous_notice != context['notice_id']:
        reason = 'edition_ownership_requires_requalification'
    if association['unit_key'] != 'whole' and context.get('unit_locator', {}).get('raw_revision') != pinned['raw_revision']:
        reason = 'act_locator_requires_revalidation'
    try:
        fence = capture_routes(db, ['shared-resources', 'source:' + previous['source_id']], 'v2')
    except RouteChanged:
        fence, reason = previous['_ingestion_fence'], 'source_owner_requires_requalification'
    effective = {'semantic_generation': resource['semantic_generation'], 'context': context}
    return {**effective, 'raw_revision': pinned['raw_revision'], 'source_id': previous['source_id'], '_ingestion_fence': fence}, identity(effective), reason


def _prepare_canonical_association(db, key, canonical, resource, unit, current, target, fingerprint, reason, fresh):
    now = int(time.time())
    if current is None:
        db.execute('''INSERT INTO contest_resources
            (id,workspace_id,resource_key,unit_key,desired_generation,desired_input,input_fingerprint,state,reason,updated_at)
            VALUES (?,?,?,?,1,?,?,?,?,?)''',
            (key, canonical, resource, unit, encode(target), fingerprint, 'ready' if reason is None else 'waiting', reason, now))
    elif fresh:
        db.execute('''UPDATE contest_resources SET desired_generation=desired_generation+1,desired_input=?,input_fingerprint=?,
            state=CASE WHEN state='running' AND CAST(? AS TEXT) IS NULL THEN state ELSE ? END,
            result=CASE WHEN CAST(? AS TEXT) IS NOT NULL THEN NULL ELSE result END,reason=?,attempts=0,updated_at=? WHERE id=?''',
            (encode(target), fingerprint, reason, 'ready' if reason is None else 'waiting', reason, reason, now, key))


def _retire_alias_association(db, old, canonical):
    db.execute('''INSERT INTO resource_provenance SELECT ?,edge_key,payload FROM resource_provenance
        WHERE association_id=? ON CONFLICT(association_id,edge_key) DO NOTHING''', (canonical, old))
    db.execute("UPDATE contest_resources SET state='suppressed',reason=? WHERE id=?", ('identity_merged_into:' + canonical, old))
    db.execute("UPDATE ingestion_executions SET state='superseded' WHERE association_id=? AND state='running'", (old,))
    db.execute("""UPDATE worker_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,last_error=?,updated_at=?
        WHERE job_key=? AND state IN ('queued','running','dead')""",
        ('Workspace identity merged', int(time.time()), 'contest_resource:' + old))


def _redirect_workspace(db, alias, canonical, proof):
    db.execute('''INSERT INTO workspace_documents SELECT DISTINCT ?,d.url,d.kind,d.priority,d.archive_key,d.metadata,d.updated_at
        FROM workspace_documents d JOIN linked_resources r ON r.url=d.url JOIN contest_resources c ON c.resource_key=r.resource_key
        WHERE d.workspace_id=? AND c.workspace_id=? AND c.state NOT IN ('suppressed','waiting')
        ON CONFLICT(workspace_id,url) DO NOTHING''', (canonical, alias, canonical))
    db.execute('''INSERT INTO workspace_documents SELECT ?,d.url,d.kind,d.priority,d.archive_key,d.metadata,d.updated_at
        FROM workspace_documents d WHERE d.workspace_id=? AND EXISTS (
            SELECT 1 FROM ingestion_resource_grants g JOIN linked_resources r ON r.resource_key=g.resource_key
            WHERE g.workspace_id=? AND g.active=1 AND r.url=d.url)
        ON CONFLICT(workspace_id,url) DO NOTHING''', (canonical, alias, alias))
    db.execute('UPDATE ingestion_resource_grants SET workspace_id=? WHERE workspace_id=?', (canonical, alias))
    db.execute('''INSERT INTO workspace_publications SELECT ?,p.url,p.source_id,p.observation_id,p.published_at
        FROM workspace_publications p WHERE p.workspace_id=? AND EXISTS (
            SELECT 1 FROM workspace_record_links l JOIN discovery_record_observations o ON
            o.source_id=l.source_id AND o.record_key=l.record_key AND o.revision=l.revision
            WHERE l.workspace_id=? AND o.observation_id=p.observation_id)
        ON CONFLICT(workspace_id,url,source_id) DO NOTHING''', (canonical, alias, alias))
    db.execute('UPDATE workspace_record_links SET workspace_id=? WHERE workspace_id=?', (canonical, alias))
    db.execute('UPDATE discovery_records SET workspace_id=? WHERE workspace_id=?', (canonical, alias))
    db.execute("UPDATE contest_workspaces SET canonical_id=?,processing_state='redirected' WHERE id=?", (canonical, alias))
    db.execute('INSERT INTO workspace_identity_aliases VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
               ('workspace:' + alias, canonical, proof, int(time.time())))
    db.execute("UPDATE ingestion_subjects SET state='waiting',reason=? WHERE kind='workspace' AND reference_id=?",
               ('identity_merged_into:' + canonical, alias))
    for key in (alias, canonical):
        db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
            ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''', (key,))


def _finish_merge(db, job, result):
    if job is None:
        return result
    verify_lease(db, job)
    db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?", (int(time.time()), job['id']))
    return Acknowledged('merged' if result['merged'] else 'identity_conflict')
