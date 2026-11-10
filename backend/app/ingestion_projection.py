"""Apply current cited role and lifecycle evidence to canonical v2 workspaces."""
import json
import time
from datetime import datetime

from collectors.archive import ArchiveEvidenceUnavailable
from .catalog_window import BRAZIL
from .ingestion_continuation_context import continuation_token
from .ingestion_resources import immutable_input
from .ingestion_fact_policy import fact_policy, fact_policy_is_current
from .ingestion_fact_context import fact_context
from .ingestion_employers import employer_evidence_current
from .ingestion_employment_facts import apply_document_frameworks
from .ingestion_event_scope_resolution import resolve_role_scopes
from .ingestion_lifecycle import currentness
from .ingestion_permissions import require_resource_permission
from .ingestion_record_context import evidence_context, require_record_context
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import canonical_workspace, encode, identifier, identity, lock_admission_pool, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease


def dispatch_workspace_projections(repo, sources):
    """Recover dirty projections and bounded archive-only authorization claim work."""
    if not isinstance(sources, (set, list, tuple)):
        raise ValueError('Invalid workspace projection sources')
    sources = sorted({identifier(source) for source in sources})
    from .ingestion_allocation_rechecks import dispatch_allocation_rechecks
    jobs = _dispatch_required_projections(repo) + dispatch_allocation_rechecks(repo)
    if not sources:
        return jobs
    from .ingestion_claim_backfill import dispatch_claim_backfills
    jobs.extend(dispatch_claim_backfills(repo, sources))
    policy = fact_policy(repo)
    day = datetime.now(BRAZIL).date().isoformat()
    for offset in range(0, len(sources), 500):
        batch = sources[offset:offset + 500]
        with repo.connection() as db:
            source = repo._json_field(db, 'w.payload', 'identity_evidence', 'source_id')
            rows = db.execute('''SELECT w.id,w.payload FROM contest_workspaces w
                JOIN ingestion_projection_requests request ON request.workspace_id=w.id
                LEFT JOIN ingestion_projection_checks checked ON checked.workspace_id=w.id
                LEFT JOIN ingestion_projection_fact_inputs fact_input ON fact_input.workspace_id=w.id
                WHERE w.canonical_id IS NULL AND (request.desired_generation>request.applied_generation
                OR checked.checked_day IS NULL OR checked.checked_day<>? OR fact_input.policy_version IS NULL
                OR fact_input.policy_version<>?) AND ''' + source + ' IN ('
                + ','.join('?' for _ in batch) + ') ORDER BY COALESCE(checked.updated_at,0),w.id LIMIT 100', (day, policy['version'], *batch)).fetchall()
        for row in rows:
            source = json.loads(row['payload'])['identity_evidence']['source_id']
            job = _enqueue_projection(repo, row['id'], source)
            if job is not None:
                jobs.append(job)
    return jobs


def _dispatch_required_projections(repo):
    # Retraction is cache maintenance, not a new account search. A selection
    # change cannot strand an already required publication fence indefinitely.
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('hierarchy_projections','',0) ON CONFLICT DO NOTHING")
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='hierarchy_projections'").fetchone()[0]
        source = repo._json_field(db, 'workspace.payload', 'identity_evidence', 'source_id')
        query = '''SELECT workspace.id,workspace.payload FROM contest_workspaces workspace
            JOIN ingestion_projection_requests request ON request.workspace_id=workspace.id
            JOIN ingestion_routes route ON route.id='source:' || ''' + source + ''' AND route.mode='v2'
            JOIN ingestion_routes shared ON shared.id='shared-resources' AND shared.mode='v2'
            WHERE workspace.canonical_id IS NULL AND (
                EXISTS (SELECT 1 FROM page_validation_projection_targets validation_target WHERE validation_target.workspace_id=workspace.id
                        AND (request.applied_generation<validation_target.target_generation OR
                             (validation_target.required_published_revision IS NULL AND EXISTS (
                               SELECT 1 FROM ingestion_routes publisher WHERE publisher.id='catalog-publication' AND publisher.mode='v2')))) OR
                EXISTS (SELECT 1 FROM ingestion_hierarchy_projection_fences fence
                        WHERE fence.workspace_id=workspace.id AND request.applied_generation<fence.generation)
                OR EXISTS (SELECT 1 FROM gazette_replay_projection_targets target
                        JOIN gazette_replay_events event ON event.index_id=target.index_id
                        WHERE target.workspace_id=workspace.id AND event.state<>'complete' AND target.round=event.round
                        AND request.applied_generation<target.target_generation))
            AND workspace.id>? ORDER BY workspace.id LIMIT 100'''
        rows = db.execute(query, (cursor,)).fetchall()
        if not rows and cursor:
            rows = db.execute(query, ('',)).fetchall()
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='hierarchy_projections'",
                   (rows[-1]['id'] if rows else '', int(time.time())))
    jobs = []
    for row in rows:
        source = json.loads(row['payload'])['identity_evidence']['source_id']
        job = _enqueue_projection(repo, row['id'], source)
        if job is not None:
            jobs.append(job)
    return jobs


def _enqueue_projection(repo, workspace, source):
    try:
        with transaction(repo) as db:
            publication = db.execute("SELECT mode FROM ingestion_routes WHERE id='catalog-publication'").fetchone()
            publishing = publication is not None and publication['mode'] == 'v2'
            routes = ['shared-resources', 'source:' + source] + (['catalog-publication'] if publishing else [])
            fence = capture_routes(db, routes, 'v2')
            return JobQueue(repo).enqueue('ingestion_project', 'workspace_projection:' + workspace,
                {'workspace_id': workspace, 'source_id': source, 'publish': publishing, '_ingestion_fence': fence}, transaction=db)
    except RouteChanged:
        return None


def project_workspace(repo, job, now=None, evidence_as_of=None):
    """Apply an evidence snapshot only if its identity, owned inputs and request generation stay current."""
    workspace = identifier(job['payload'].get('workspace_id'))
    clock = datetime.now(BRAZIL) if now is None else now
    if not isinstance(clock, datetime) or clock.tzinfo is None:
        raise ValueError('Workspace projection requires an aware clock')
    knowledge = clock if evidence_as_of is None else evidence_as_of
    if not isinstance(knowledge, datetime) or knowledge.tzinfo is None or knowledge < clock:
        raise ValueError('Evidence clock must be aware and no earlier than decision time')
    # Retrospective replay may use later knowledge without changing observation timestamps.
    # Workers omit this argument, preserving their single current-time boundary.

    with repo.connection() as db:
        row = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()
        request = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?', (workspace,)).fetchone()
    if row is None or request is None:
        raise ValueError('Missing workspace projection request')
    payload = json.loads(row['payload'])
    identity = payload['identity_evidence']
    if identity['source_id'] != job['payload']['source_id']:
        raise RouteChanged('Projection identity uses another source route')
    try:
        context = evidence_context(repo, identity['source_id'], identity['record_key'], identity['record_revision'])
    except (RouteChanged, ArchiveEvidenceUnavailable):
        context = None
    with transaction(repo) as db:
        employer_current = employer_evidence_current(db, payload)
    policy = fact_policy(repo)
    facts, inputs, blocked = _workspace_facts(repo, workspace, policy['version'])
    roles, events = _merged_facts(facts)
    from .ingestion_authorization_projection import authorization_claim_snapshot
    claims = authorization_claim_snapshot(repo, payload, inputs, knowledge) if context is not None and employer_current and not blocked else []
    decision = currentness(payload, roles, events, complete_roles=False, now=clock)
    previous_terminal = payload.get('catalog_decision', {}).get('stage') in ('registration_closed', 'finalized', 'cancelled', 'suspended')
    reopening = any(event['type'] == 'reopening' for event in events)
    if previous_terminal and decision['inclusion'] == 'active' and not reopening:
        decision = {'inclusion': 'preliminary', 'stage': 'unknown', 'reason': 'terminal_state_requires_reopening',
            'unknown_fields': ['operative_reopening'], 'role_ids': [], 'evidence': [], 'profile_analysis_allowed': False}
    if context is None or blocked:
        decision = {'inclusion': 'preliminary', 'stage': 'unknown',
            'reason': 'official_identity_evidence_unavailable' if context is None else 'evidence_processing_limit',
            'unknown_fields': ['official_identity_evidence' if context is None else 'evidence_processing_limit'],
            'role_ids': [], 'evidence': [], 'profile_analysis_allowed': False}
    elif not employer_current:
        decision = {'inclusion': 'preliminary', 'stage': 'unknown', 'reason': 'employing_institution_evidence_unavailable',
            'unknown_fields': ['verified_employing_institution'], 'role_ids': [], 'evidence': [], 'profile_analysis_allowed': False}
    return _apply_projection(repo, job, row['payload'], request['desired_generation'], context, inputs, roles, events, decision, clock, policy, employer_current, claims, knowledge)


def _workspace_facts(repo, workspace, policy_version):
    with repo.connection() as db:
        # Extraction progress and empty supplementary pages cannot invalidate
        # already proved eligibility. Only domain facts consume this read budget.
        contributes = '(' + ' OR '.join(repo._json_field(db, 'fact.payload', field) + "<>'[]'"
            for field in ('roles', 'scope_roles', 'events', 'employment_frameworks', 'allocation_tables')) + ' OR ' \
            + repo._json_field(db, 'fact.payload', 'opening_notice') + " IN ('1','true'))"
        rows = db.execute('''SELECT c.*,r.semantic_generation AS latest FROM contest_resources c
            JOIN ingestion_resource_state r ON r.resource_key=c.resource_key
            WHERE c.workspace_id=? AND EXISTS (SELECT 1 FROM ingestion_page_facts fact
                WHERE fact.association_id=c.id AND fact.generation=c.desired_generation AND fact.policy_version=?
                AND ''' + contributes + ') ORDER BY c.resource_key,c.id LIMIT 129', (workspace, policy_version)).fetchall()
    if len(rows) > 128:
        return [], [], True
    facts, inputs, size = [], [], 0
    for row in rows:
        target = json.loads(row['desired_input'])
        if (target.get('context', {}).get('permission') != {'workspace_id': workspace, 'resource_key': row['resource_key'], 'unit_key': row['unit_key']}
                or target['semantic_generation'] != row['latest']):
            continue
        try:
            with transaction(repo) as db:
                # Stored facts outlive their original worker epoch. Pin today's read owner
                # and revalidate the official grant; never authorize a stale worker write.
                read_fence = capture_routes(db, ['shared-resources', 'source:' + target['source_id']], 'v2')
                require_resource_permission(db, target)
                context = fact_context(db, dict(row), target)
                document = immutable_input(db, row['resource_key'], target['semantic_generation'])['document']
                dependencies = []
                association_facts = []
                cursor, cursor_stage = 0, ''
                while True:
                    batch = db.execute('''SELECT page,stage,payload FROM ingestion_page_facts fact WHERE association_id=? AND generation=?
                        AND policy_version=? AND ''' + contributes + ' AND ' + repo._json_field(db, 'fact.payload', 'fact_context', 'fingerprint') + '''=?
                        AND (page>? OR (page=? AND stage>?)) ORDER BY page,stage LIMIT 8''',
                        (row['id'], row['desired_generation'], policy_version, context['fingerprint'], cursor, cursor, cursor_stage)).fetchall()
                    from .ingestion_validated_facts import validated_tokens
                    tokens=validated_tokens(db,repo,row,document,[fact['page'] for fact in batch]) if batch and document['media_type']=='application/pdf' else None
                    for fact in batch:
                        # Stale facts still consume database work and the shared read budget.
                        size += len(fact['payload'].encode())
                        if size > 250000:
                            return [], [], True
                        parsed = json.loads(fact['payload'])
                        token = (tokens.get(fact['page'],(None,None))[1] if tokens is not None else
                                 continuation_token(db, repo, row, document, fact['page'], fact['stage']))
                        if parsed.get('continuation_context', 'none') != token:
                            continue
                        dependencies.append({'page': fact['page'], 'stage': fact['stage'], 'token': token, 'fingerprint': identity(parsed)})
                        association_facts.append(parsed)
                    if len(batch) < 8:
                        break
                    cursor, cursor_stage = batch[-1]['page'], batch[-1]['stage']
                facts.extend(association_facts)
                inputs.append({**dict(row), 'read_fence': read_fence, 'fact_context': context['fingerprint'],
                    'fact_dependencies': dependencies, 'fact_document': document, 'fact_policy_version': policy_version})
        except RouteChanged:
            continue
    return facts, inputs, False


def _merged_facts(facts):
    roles, events = {}, {}
    scope_roles = {}
    for fact in facts:
        for role in fact.get('scope_roles', []):
            scope_roles[role['id']] = role
        for event in fact['events']:
            events[encode(event)] = event
        for role in fact['roles']:
            roles.setdefault(role['id'], []).append(role)
    merged = []
    for variants in roles.values():
        role = dict(variants[0])
        for field in ('regime', 'block_id'):
            known = {value[field] for value in variants if value[field] is not None}
            role[field] = next(iter(known)) if len(known) == 1 else None
        places = {json.dumps(value['workplaces'], sort_keys=True) for value in variants if value['workplaces']}
        role['workplaces'] = json.loads(next(iter(places))) if len(places) == 1 else []
        role['evidence'] = {field: list({encode(proof): proof for value in variants for proof in value['evidence'][field]}.values())
                            for field in role['evidence']}
        merged.append(role)
    return apply_document_frameworks(merged, facts), resolve_role_scopes(list(events.values()), list(scope_roles.values()))


def _apply_projection(repo, job, previous, generation, context, inputs, roles, events, decision, clock, policy, employer_current, claims, evidence_as_of=None):
    workspace = job['payload']['workspace_id']
    # Keep evidence fencing, suppression, publication readiness and acknowledgement in one transaction.
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        # Match CPU admission's pool-before-workspace order while changing runnable work.
        lock_admission_pool(db)
        if context is not None:
            require_record_context(db, context)
        from .ingestion_authorization_claims import require_authorization_claim_current
        for snapshot in claims:
            guard_routes(db, 'ingestion_project', {'source_id': snapshot['claim']['source_id'], '_ingestion_fence': snapshot['fence']})
            require_authorization_claim_current(db, snapshot['context'], snapshot['claim'], clock if evidence_as_of is None else evidence_as_of)
        if employer_evidence_current(db, json.loads(previous)) != employer_current:
            raise RouteChanged('Employing institution authority changed before catalog application')
        for row in inputs:
            target = json.loads(row['desired_input'])
            guard_routes(db, 'ingestion_project', {'source_id': target['source_id'], '_ingestion_fence': row['read_fence']})
            require_resource_permission(db, json.loads(row['desired_input']))
            if fact_context(db, row, target)['fingerprint'] != row['fact_context']:
                raise RouteChanged('Publication context changed before catalog application')
            from .ingestion_validated_facts import validated_tokens
            current_tokens={}
            validation_mode=False
            dependencies=row['fact_dependencies']
            for start in range(0,len(dependencies),8):
                batch=validated_tokens(db,repo,row,row['fact_document'],[item['page'] for item in dependencies[start:start+8]]) if row['fact_document']['media_type']=='application/pdf' else None
                if batch is not None:
                    validation_mode=True
                    current_tokens.update(batch)
            for dependency in dependencies:
                suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
                fact = db.execute('''SELECT payload FROM ingestion_page_facts WHERE association_id=? AND generation=?
                    AND policy_version=? AND page=? AND stage=?''' + suffix,
                    (row['id'], row['desired_generation'], row['fact_policy_version'],
                     dependency['page'], dependency['stage'])).fetchone()
                if fact is None or identity(json.loads(fact['payload'])) != dependency['fingerprint']:
                    raise RouteChanged('Projection page facts changed before catalog application')
                token=(current_tokens.get(dependency['page'],(None,None))[1] if validation_mode else
                       continuation_token(db,repo,row,row['fact_document'],dependency['page'],dependency['stage']))
                if token != dependency['token']:
                    raise RouteChanged('Continued table predecessor changed before catalog application')
        if canonical_workspace(db, workspace) != workspace:
            raise RouteChanged('Projection workspace identity changed')
        for row in inputs:
            target = json.loads(row['desired_input'])
            current = db.execute('''SELECT c.desired_generation,c.desired_input,r.semantic_generation FROM contest_resources c
                JOIN ingestion_resource_state r ON r.resource_key=c.resource_key WHERE c.id=?''', (row['id'],)).fetchone()
            if (current is None or current['desired_generation'] != row['desired_generation'] or current['desired_input'] != row['desired_input']
                    or current['semantic_generation'] != target['semantic_generation']):
                raise RouteChanged('Projection resource evidence changed')
        payload = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()['payload']
        request = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?', (workspace,)).fetchone()
        if payload != previous or request['desired_generation'] != generation or not fact_policy_is_current(db, policy['fingerprint']):
            verify_lease(db, job)
            db.execute("UPDATE worker_jobs SET state='queued',attempts=0,available_at=?,lease_token=NULL,lease_until=NULL WHERE id=?", (int(time.time()), job['id']))
            return Acknowledged('projection_continued')
        item = json.loads(payload)
        from .ingestion_authorization_projection import reconcile_owned_authorizations
        original = item.get('original_published_at')
        eligible_allocation = (context is not None and employer_current and original is not None
            and original[:10] <= clock.date().isoformat()
            and decision['stage'] not in ('cancelled', 'suspended')
            and decision['reason'] != 'evidence_processing_limit')
        reconcile_owned_authorizations(db, item, inputs, [snapshot['claim'] for snapshot in claims], eligible_allocation)
        if context is not None and employer_current:
            from .ingestion_authorization_projection import request_authorization_readmission
            request_authorization_readmission(db, repo, item, context)
        item.update(catalog_decision=decision, facts={'roles': roles, 'events': events, 'complete_roles': False},
                    profile_analysis_allowed=decision['profile_analysis_allowed'])
        item['eligibility'] = {'status': decision['inclusion'], 'reason': decision['reason'], 'unknown_fields': decision['unknown_fields']}
        if decision['stage'] in ('authorized', 'published', 'registration_open', 'registration_closed', 'finalized', 'cancelled', 'suspended', 'unknown'):
            item['status'] = decision['stage']
        if decision['inclusion'] == 'excluded':
            _suppress_deep_work(db, item)
        elif decision['inclusion'] == 'active':
            # The projection's terminal-state guard already requires reopening for a
            # closed contest. A future publication entering today's window needs none.
            _resume_current_work(db, repo, inputs)
        verify_lease(db, job)
        if job['payload'].get('publish') is True:
            from .ingestion_publication import publish_workspace
            publish_workspace(db, item, decision, roles, events, clock)
        db.execute('UPDATE contest_workspaces SET payload=?,updated_at=? WHERE id=?', (encode(item), int(time.time()), workspace))
        db.execute('UPDATE ingestion_projection_requests SET applied_generation=? WHERE workspace_id=?', (generation, workspace))
        if job['payload'].get('publish') is True:
            revision=db.execute('SELECT revision FROM catalog_state WHERE id=1').fetchone()[0]
            db.execute('UPDATE page_validation_projection_targets SET required_published_revision=? WHERE workspace_id=? AND target_generation<=? AND required_published_revision IS NULL',
                       (revision,workspace,generation))
        db.execute('''INSERT INTO ingestion_projection_checks VALUES (?,?,?,?) ON CONFLICT(workspace_id)
            DO UPDATE SET checked_day=excluded.checked_day,reason=excluded.reason,updated_at=excluded.updated_at''',
            (workspace, clock.date().isoformat(), decision['reason'], int(time.time())))
        db.execute('''INSERT INTO ingestion_projection_fact_inputs VALUES (?,?) ON CONFLICT(workspace_id)
            DO UPDATE SET policy_version=excluded.policy_version''', (workspace, policy['version']))
        db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?", (int(time.time()), job['id']))
    return Acknowledged('workspace_projected')


def _suppress_deep_work(db, workspace):
    from .ingestion_work import lock_association
    from .ingestion_work_policy import association_is_legal_update
    rows = db.execute('SELECT id FROM contest_resources WHERE workspace_id=? ORDER BY resource_key,id', (workspace['id'],)).fetchall()
    associations = [lock_association(db, row['id']) for row in rows]
    for association in associations:
        if association['state'] == 'failed' or association_is_legal_update(db, workspace, dict(association)):
            continue
        db.execute("UPDATE contest_resources SET state='suppressed',reason='contest_no_longer_current' WHERE id=?", (association['id'],))
        db.execute("""UPDATE ingestion_subjects SET state='waiting',reason='contest_no_longer_current'
            WHERE kind='workspace' AND reference_id=? AND state='ready' AND payload=?""",
            (workspace['id'], encode({'association_id': association['id'], 'generation': association['desired_generation']})))
        # A running child keeps its lease and physical slot until exit; its result cannot reactivate the association.
        db.execute('''UPDATE worker_jobs SET state='cancelled',last_error='contest_no_longer_current',
            lease_token=NULL,lease_until=NULL WHERE job_key=? AND state='queued' ''', ('contest_resource:' + association['id'],))


def _resume_current_work(db, repo, inputs):
    from .ingestion_work import lock_association, _schedule
    associations = [lock_association(db, row['id']) for row in inputs]
    for association in associations:
        if association['state'] != 'suppressed' or association['reason'] != 'contest_no_longer_current':
            continue
        pending = association['desired_generation'] > association['applied_generation']
        db.execute('UPDATE contest_resources SET state=?,reason=NULL WHERE id=?',
                   ('ready' if pending else 'idle', association['id']))
        if pending and association['attempts'] < association['max_attempts']:
            _schedule(db, repo, association['id'], json.loads(association['desired_input']))
