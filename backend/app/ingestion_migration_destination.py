"""Find existing, evidence-backed work without authorizing queue retirement."""
import json

from .ingestion_employers import employer_evidence_current
from .ingestion_permissions import _current_grant, require_resource_permission
from .ingestion_queue_manifest import _current_routes
from .ingestion_resources import immutable_input
from .ingestion_routes import RouteChanged
from .ingestion_storage import canonical_workspace, identity, identifier, transaction


def assess_destination(repo, assessment, allow_paused=False):
    """Inspect one frozen duplicate pair for a current canonical destination."""
    if type(allow_paused) is not bool:
        raise ValueError('Paused preview policy must be boolean')
    if not isinstance(assessment, dict) or assessment.get('disposition') != 'requires_destination_proof':
        raise ValueError('A preliminary duplicate assessment is required')
    candidate = identifier(assessment.get('candidate_id'))
    representative = identifier(assessment.get('representative_id'))
    if candidate == representative or assessment.get('retirement_authorized') is not False:
        raise ValueError('Distinct non-authorizing duplicate evidence is required')
    payload = assessment.get('payload')
    if not isinstance(payload, dict):
        raise ValueError('A duplicate payload is required')
    origin, resource = identifier(payload.get('origin_key')), identifier(payload.get('resource_key'))
    with transaction(repo) as db:
        rows = db.execute('SELECT * FROM worker_jobs WHERE id IN (?,?)', (candidate, representative)).fetchall()
        current = {row['id']: dict(row) for row in rows}
        if current.get(candidate) != assessment.get('candidate_original') or current.get(representative) != assessment.get('representative_original'):
            return _defer('duplicate_rows_changed')
        try:
            pair = (current[candidate], current[representative])
            if (any(row['state'] != 'queued' or row['lease_token'] is not None or row['lease_until'] is not None for row in pair)
                    or pair[0]['kind'] != pair[1]['kind']
                    or pair[0]['kind'] not in ('contest_attach', 'document_link_attach')
                    or any(json.loads(row['payload']) != payload for row in pair)):
                return _defer('duplicate_pair_unproven')
        except (KeyError, TypeError, ValueError):
            return _defer('duplicate_pair_unproven')
        origin_row = db.execute('''SELECT o.resource_key,o.observation_id,s.source_id
            FROM linked_resource_origins o JOIN source_observations p ON p.rowid=o.observation_id
            JOIN source_runs s ON s.id=p.run_id WHERE o.origin_key=?''', (origin,)).fetchone()
        if origin_row is None or origin_row['resource_key'] != resource:
            return _defer('origin_resource_unproven')
        source = origin_row['source_id']
        if payload.get('source_id', source) != source:
            return _defer('origin_source_mismatch')
        links = db.execute('''SELECT w.workspace_id,w.record_key,w.revision FROM discovery_record_observations o
            JOIN workspace_record_links w ON w.source_id=o.source_id AND w.record_key=o.record_key AND w.revision=o.revision
            JOIN discovery_records r ON r.source_id=w.source_id AND r.record_key=w.record_key AND r.revision=w.revision
            WHERE o.source_id=? AND o.observation_id=? ORDER BY w.record_key,w.revision,w.workspace_id''', (source, origin_row['observation_id'])).fetchall()
        candidates = []
        for link in links:
            grants = db.execute('''SELECT * FROM ingestion_resource_grants WHERE workspace_id=? AND resource_key=?
                AND source_id=? AND record_key=? AND record_revision=? AND active=1 ORDER BY id''',
                (link['workspace_id'], resource, source, link['record_key'], link['revision'])).fetchall()
            for grant in grants:
                proof = _association_destination(db, grant, allow_paused)
                if proof is not None:
                    candidates.append({**proof, 'grant_id': grant['id'], 'record_key': grant['record_key'],
                                       'record_revision': grant['record_revision']})
        # Permission checks precede canonical workspace locks, as in normal workers.
        candidates=[proof for proof in sorted(candidates,key=lambda proof:proof['workspace_id'])
                    if canonical_workspace(db,proof['workspace_id'])==proof['workspace_id']]
        if len(candidates) != 1:
            return _defer('destination_missing_or_ambiguous')
        disposition = ('destination_requires_rebinding' if candidates[0]['work'].endswith('_requires_rebinding')
                       else 'destination_evidenced')
        return {'disposition': disposition, 'retirement_authorized': False,
                'candidate_id': candidate, 'representative_id': representative,
                'origin_key': origin, 'observation_id': origin_row['observation_id'],
                'source_id': source, 'destination': candidates[0],
                'proposed_provenance': {'origin_key': origin, 'source_id': source,
                                        'observation_id': origin_row['observation_id']},
                'next_action': 'revalidate_under_migration_locks_and_preserve_origin'}


def _association_destination(db, grant, allow_paused):
    workspace, resource, unit = grant['workspace_id'], grant['resource_key'], grant['unit_key']
    association_id = identity({'workspace': workspace, 'resource': resource, 'unit': unit})
    row = db.execute('SELECT * FROM contest_resources WHERE id=?', (association_id,)).fetchone()
    if row is None or (row['workspace_id'], row['resource_key'], row['unit_key']) != (workspace, resource, unit):
        return None
    try:
        desired = json.loads(row['desired_input'])
        context = desired['context']
        record = db.execute('SELECT payload,processing_state FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()
        # Identity merging blocks reconciliation; its destination proof must honor the same boundary.
        if record is None or record['processing_state'] == 'merging':
            return None
        subject = json.loads(record['payload'])
        if (subject.get('identity_state') != 'confirmed' or not subject.get('institution_id')
                or not subject.get('notice_id') or context.get('institution') != subject['institution_id']
                or context.get('notice_id') != subject['notice_id']
                or not subject.get('identity_evidence', {}).get('employer')
                or not employer_evidence_current(db, subject)):
            return None
        if context['permission'] != {'workspace_id': workspace, 'resource_key': resource, 'unit_key': unit}:
            return None
        if desired['source_id'] != grant['source_id']:
            return None
        active = _current_routes(db, desired['_ingestion_fence'], desired['source_id'])
        if not active and not (allow_paused and _paused_rebinding_candidate(db, desired)):
            return None
        require_resource_permission(db, desired)
        if not _current_grant(db, grant, context):
            return None
        state = db.execute('SELECT semantic_generation FROM ingestion_resource_state WHERE resource_key=?', (resource,)).fetchone()
        if state is None or desired['semantic_generation'] != state['semantic_generation']:
            return None
        immutable_input(db, resource, desired['semantic_generation'])
        if row['desired_generation'] == row['applied_generation'] and row['state'] == 'idle':
            applied = db.execute('SELECT 1 FROM ingestion_applications WHERE association_id=? AND generation=?',
                                 (association_id, row['applied_generation'])).fetchone()
            if applied is None:
                return None
            work = 'applied'
        elif (row['desired_generation'] > row['applied_generation'] and row['state'] == 'ready'
              and row['attempts'] < row['max_attempts']):
            job = db.execute('SELECT kind,state,payload,attempts,max_attempts FROM worker_jobs WHERE job_key=?', ('contest_resource:' + association_id,)).fetchone()
            permitted_states=('queued','cancelled','succeeded') if allow_paused and not active else ('queued',)
            if job is None or job['kind'] != 'ingestion_reconcile' or job['state'] not in permitted_states or job['attempts'] >= job['max_attempts']:
                return None
            job_payload = json.loads(job['payload'])
            if (job_payload.get('association_id') != association_id or job_payload.get('source_id') != desired['source_id']
                    or job_payload.get('_ingestion_fence') != desired['_ingestion_fence']):
                return None
            work = 'queued'
        else:
            return None
    except (ValueError, KeyError, TypeError, RouteChanged):
        return None
    if not active:
        work += '_requires_rebinding'
    return {'association_id': association_id, 'workspace_id': workspace, 'resource_key': resource,
            'unit_key': unit, 'generation': row['desired_generation'], 'work': work}


def _paused_rebinding_candidate(db, desired):
    fence, source = desired['_ingestion_fence'], desired['source_id']
    routes = fence.get('routes')
    if fence.get('protocol') != 'v2' or not isinstance(routes, dict):
        return False
    shared_epoch = routes.get('shared-resources')
    source_epoch = routes.get('source:' + source)
    if type(shared_epoch) is not int or type(source_epoch) is not int:
        return False
    shared = db.execute("SELECT mode,epoch FROM ingestion_routes WHERE id='shared-resources'").fetchone()
    catalog = db.execute("SELECT mode FROM ingestion_routes WHERE id='catalog-publication'").fetchone()
    current_source = db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?', ('source:' + source,)).fetchone()
    return bool(shared is not None and shared['mode'] == 'paused' and shared['epoch'] > shared_epoch
                and catalog is not None and catalog['mode'] == 'paused'
                and current_source is not None and current_source['mode'] == 'v2'
                and current_source['epoch'] == source_epoch)


def _defer(reason):
    return {'disposition': 'deferred', 'retirement_authorized': False, 'reason': reason}
