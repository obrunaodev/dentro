"""Reconcile owned inventory after shared bytes arrive without scanning old observation snapshots."""
import json
import time

from .ingestion_inventory import _schedule_owned_work
from .ingestion_permissions import _current_grant
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import canonical_workspace, encode, identifier, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease


def request_handoff(db, repo, resource, revision, target):
    """Commit one latest-raw handoff with a fetch result; repeated bytes create no new requirement."""
    identifier(resource)
    if type(revision) is not int or revision < 1:
        raise ValueError('Invalid materialization raw revision')
    linked = repo._json_field(db, 'payload', 'evidence', 'linked_act', 'scan_id')
    grant = db.execute('SELECT 1 FROM ingestion_resource_grants WHERE resource_key=? AND (active=1 OR ' + linked + ' IS NOT NULL) LIMIT 1', (resource,)).fetchone()
    edition = db.execute('SELECT 1 FROM ingestion_edition_requests WHERE resource_key=? LIMIT 1', (resource,)).fetchone()
    if grant is None and edition is None:
        return
    semantic = db.execute('SELECT semantic_generation FROM ingestion_resource_state WHERE resource_key=?', (resource,)).fetchone()[0]
    previous = db.execute('SELECT desired_generation FROM ingestion_handoff_semantics WHERE resource_key=?', (resource,)).fetchone()
    changed_semantics = previous is None or previous['desired_generation'] < semantic
    db.execute('''INSERT INTO ingestion_handoff_semantics(resource_key,desired_generation) VALUES (?,?)
        ON CONFLICT(resource_key) DO UPDATE SET desired_generation=excluded.desired_generation
        WHERE ingestion_handoff_semantics.desired_generation<excluded.desired_generation''', (resource, semantic))
    payload = {'resource_key': resource, 'source_id': target['source_id'], '_ingestion_fence': target['_ingestion_fence']}
    db.execute('''INSERT INTO ingestion_resource_handoffs(resource_key,desired_raw,payload) VALUES (?,?,?)
        ON CONFLICT(resource_key) DO UPDATE SET desired_raw=excluded.desired_raw,cursor='',payload=excluded.payload
        WHERE ingestion_resource_handoffs.desired_raw<excluded.desired_raw OR ?''', (resource, revision, encode(payload), changed_semantics))
    row = db.execute('SELECT desired_raw,applied_raw FROM ingestion_resource_handoffs WHERE resource_key=?', (resource,)).fetchone()
    pending_semantics = db.execute('SELECT desired_generation>applied_generation FROM ingestion_handoff_semantics WHERE resource_key=?', (resource,)).fetchone()[0]
    if row['desired_raw'] > row['applied_raw'] or pending_semantics:
        JobQueue(repo).enqueue('ingestion_materialize', 'resource_materialize:' + resource, payload, transaction=db)
        if changed_semantics:
            from .ingestion_lead_admission import invalidate_lead_handoff
            invalidate_lead_handoff(db, resource)


def materialize_resource(repo, job):
    """Schedule at most 32 current owned units, preserving one continuation and its cursor."""
    resource = identifier(job['payload'].get('resource_key'))
    with repo.connection() as db:
        handoff = db.execute('SELECT * FROM ingestion_resource_handoffs WHERE resource_key=?', (resource,)).fetchone()
        if handoff is None:
            raise ValueError('Missing resource handoff')
        semantic = db.execute('SELECT desired_generation FROM ingestion_handoff_semantics WHERE resource_key=?', (resource,)).fetchone()
        edition_cursor = handoff['cursor'].startswith('edition:')
        linked = repo._json_field(db, 'payload', 'evidence', 'linked_act', 'scan_id')
        grants = [] if edition_cursor else db.execute('''SELECT * FROM ingestion_resource_grants WHERE resource_key=? AND (active=1 OR '''
            + linked + ''' IS NOT NULL) AND id>? ORDER BY id LIMIT 32''', (resource, handoff['cursor'])).fetchall()
        editions = db.execute('''SELECT * FROM ingestion_edition_requests WHERE resource_key=? AND id>?
            ORDER BY id LIMIT ?''', (resource, handoff['cursor'][8:] if edition_cursor else '', 32 - len(grants))).fetchall()
    # Each grant has its own transaction and namespace. A revoked one cannot retract another's permission.
    for grant in grants:
        _materialize_grant(repo, job, grant)
    from .ingestion_edition_acquisition import materialize_edition
    from .ingestion_routes import RouteChanged
    for edition in editions:
        try:
            materialize_edition(repo, job, dict(edition))
        except RouteChanged:
            continue
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        semantic_now = db.execute('SELECT desired_generation FROM ingestion_handoff_semantics WHERE resource_key=?' + suffix, (resource,)).fetchone()
        current = db.execute('SELECT * FROM ingestion_resource_handoffs WHERE resource_key=?' + suffix, (resource,)).fetchone()
        verify_lease(db, job)
        semantic_changed = semantic_now is not None and (semantic is None or semantic_now['desired_generation'] != semantic['desired_generation'])
        latest = current['desired_raw'] != handoff['desired_raw'] or current['cursor'] != handoff['cursor'] or semantic_changed
        continuation = latest or len(grants) + len(editions) == 32
        cursor = (current['cursor'] if latest else 'edition:' + editions[-1]['id'] if continuation and editions
                  else grants[-1]['id'] if continuation else '')
        db.execute('UPDATE ingestion_resource_handoffs SET cursor=?,applied_raw=? WHERE resource_key=?',
                   (cursor, current['applied_raw'] if continuation else current['desired_raw'], resource))
        if not continuation and semantic_now is not None:
            db.execute('UPDATE ingestion_handoff_semantics SET applied_generation=desired_generation WHERE resource_key=?', (resource,))
        db.execute('''UPDATE worker_jobs SET state=?,payload=?,attempts=?,available_at=?,lease_token=NULL,lease_until=NULL,
            updated_at=? WHERE id=?''', ('queued' if continuation else 'succeeded', current['payload'], 0 if continuation else job['attempts'],
                int(time.time()), int(time.time()), job['id']))
    return Acknowledged('continued' if continuation else 'materialized')


def _materialize_grant(repo, job, grant):
    proof = json.loads(grant['payload'])
    if 'lead_pdf' in proof['evidence']:
        from .ingestion_lead_admission import request_changed_lead_admission
        try:
            if request_changed_lead_admission(repo, job, grant):
                return
        except RouteChanged:
            return
    linked_context = None
    if 'linked_act' in proof['evidence']:
        from .ingestion_record_context import evidence_context
        try:
            linked_context = evidence_context(repo, grant['source_id'], grant['record_key'], grant['record_revision'])
        except (RouteChanged, ValueError, OSError):
            pass
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        if linked_context is not None:
            from .ingestion_record_context import require_record_context
            try:
                require_record_context(db, linked_context)
            except RouteChanged:
                linked_context = None
        if 'linked_act' in proof['evidence']:
            from .ingestion_linked_act_grant import invalidate_changed_linked_act
            if invalidate_changed_linked_act(db, repo, job, grant, proof, linked_context):
                return
        context = {'ownership': grant['method']}
        if grant['method'] == 'isolated_act':
            context['unit_locator'] = proof['evidence']['unit_locator']
        if not _current_grant(db, grant, context):
            return
        capture_routes(db, ['shared-resources', 'source:' + grant['source_id']], 'v2')
        workspace = canonical_workspace(db, grant['workspace_id'])
        payload = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0])
        _schedule_owned_work(db, repo, {'source_id': grant['source_id'], 'record_key': grant['record_key']}, payload, grant['resource_key'], grant['unit_key'],
                             grant['id'], proof['evidence'], grant['method'], proof['url'])
        document = db.execute('SELECT payload,archive_key FROM resource_versions WHERE resource_key=? ORDER BY revision DESC LIMIT 1',
                              (grant['resource_key'],)).fetchone()
        db.execute('UPDATE workspace_documents SET archive_key=? WHERE workspace_id=? AND url=?',
                   (document['archive_key'], workspace, json.loads(document['payload'])['url']))
        verify_lease(db, job)
