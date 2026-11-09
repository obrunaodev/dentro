"""Retain evidenced legacy origins in existing v2 work without retiring jobs."""
import json

from .ingestion_employers import employer_evidence_current
from .ingestion_migration_destination import _association_destination
from .ingestion_permissions import _current_grant, require_resource_permission
from .ingestion_resources import immutable_input
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import canonical_workspace, identity, identifier, locked_row, transaction
from .ingestion_work import request_association


def retain_destination(repo, assessment):
    """Create or reuse current v2 work and preserve the legacy origin atomically."""
    if not isinstance(assessment, dict) or assessment.get('disposition') != 'requires_destination_proof':
        raise ValueError('A preliminary duplicate assessment is required')
    candidate, kept = identifier(assessment.get('candidate_id')), identifier(assessment.get('representative_id'))
    payload = assessment.get('payload')
    if candidate == kept or assessment.get('retirement_authorized') is not False or not isinstance(payload, dict):
        raise ValueError('Distinct non-authorizing duplicate evidence is required')
    origin, resource = identifier(payload.get('origin_key')), identifier(payload.get('resource_key'))
    try:
        with transaction(repo) as db:
            return _retain(db, repo, assessment, candidate, kept, origin, resource, payload)
    except RouteChanged:
        return {'disposition': 'deferred', 'reason': 'source_or_route_changed', 'retirement_authorized': False}


def _retain(db, repo, assessment, candidate, kept, origin, resource, payload):
    suffix = ' FOR SHARE OF o,p,s' if hasattr(db, 'raw') else ''
    origin_row = db.execute('''SELECT o.resource_key,o.observation_id,s.source_id FROM linked_resource_origins o
        JOIN source_observations p ON p.rowid=o.observation_id JOIN source_runs s ON s.id=p.run_id
        WHERE o.origin_key=?''', (origin,)).fetchone()
    if origin_row is None or origin_row['resource_key'] != resource:
        return _defer('origin_resource_unproven')
    source = origin_row['source_id']
    if payload.get('source_id', source) != source:
        return _defer('origin_source_mismatch')
    capture_routes(db, ['shared-resources', 'source:' + source], 'v2')
    _check_legacy_pair(db, assessment, candidate, kept, payload, lock=False)
    grants = _candidate_grants(db, source, origin_row['observation_id'], resource)
    if len(grants) != 1:
        return _defer('destination_missing_or_ambiguous')
    grant = grants[0]
    workspace = grant['workspace_id']
    subject_row = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()
    if subject_row is None:
        return _defer('workspace_unavailable')
    subject = json.loads(subject_row['payload'])
    if (subject.get('identity_state') != 'confirmed' or not subject.get('institution_id') or not subject.get('notice_id')
            or not subject.get('identity_evidence', {}).get('employer') or not employer_evidence_current(db, subject)):
        return _defer('identity_unconfirmed')
    unit = grant['unit_key']
    association = identity({'workspace': workspace, 'resource': resource, 'unit': unit})
    existing = db.execute('SELECT desired_input FROM contest_resources WHERE id=?', (association,)).fetchone()
    try:
        context = _context(grant, subject, resource) if existing is None else json.loads(existing['desired_input']).get('context')
    except (ValueError, KeyError, TypeError):
        return _defer('origin_grant_not_current')
    target = {'context': context}
    state = db.execute('SELECT semantic_generation FROM ingestion_resource_state WHERE resource_key=?', (resource,)).fetchone()
    if state is None or state['semantic_generation'] < 1:
        return _defer('immutable_input_unavailable')
    target['semantic_generation'] = state['semantic_generation']
    try:
        immutable_input(db, resource, state['semantic_generation'])
        require_resource_permission(db, target)
        if not _current_grant(db, grant, context):
            return _defer('origin_grant_not_current')
    except (ValueError, KeyError, TypeError, RouteChanged):
        return _defer('origin_grant_not_current')
    if canonical_workspace(db, workspace) != workspace:
        return _defer('workspace_superseded')
    current_subject = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()
    if current_subject is None or current_subject['payload'] != subject_row['payload']:
        raise RouteChanged('Workspace changed while acquiring its lock')
    current_state = locked_row(db, 'ingestion_resource_state', 'resource_key', resource)
    if current_state['semantic_generation'] != state['semantic_generation']:
        raise RouteChanged('Resource changed while acquiring its lock')
    current_association = db.execute('SELECT desired_input FROM contest_resources WHERE id=?', (association,)).fetchone()
    if ((existing is None) != (current_association is None)
            or existing is not None and existing['desired_input'] != current_association['desired_input']):
        raise RouteChanged('Association changed while acquiring its locks')
    if existing is not None and _association_destination(db, grant, False) is None:
        return _defer('existing_destination_not_runnable')
    edge = {'legacy_origin_key': origin, 'source_id': source, 'observation_id': origin_row['observation_id'],
            'record_key': grant['record_key'], 'record_revision': grant['record_revision']}
    association_id = request_association(repo, workspace, resource, unit, context, edge, source, connection=db)
    # Registration locks the resource before its origins; keep that order here.
    locked = db.execute('''SELECT o.resource_key,o.observation_id,s.source_id FROM linked_resource_origins o
        JOIN source_observations p ON p.rowid=o.observation_id JOIN source_runs s ON s.id=p.run_id
        WHERE o.origin_key=?''' + suffix, (origin,)).fetchone()
    if (locked is None or locked['resource_key'] != resource or locked['observation_id'] != origin_row['observation_id']
            or locked['source_id'] != source):
        raise RouteChanged('Legacy origin changed while acquiring route')
    # Lock the old rows last and roll back any newly inserted work if they changed.
    _check_legacy_pair(db, assessment, candidate, kept, payload, lock=True)
    return {'disposition': 'destination_retained', 'association_id': association_id,
            'provenance_key': identity(edge), 'retirement_authorized': False}


def _context(grant, subject, resource):
    context = {'ownership': grant['method'], 'institution': subject['institution_id'], 'notice_id': subject['notice_id'],
        'policy_revision': 1, 'permission': {'workspace_id': grant['workspace_id'], 'resource_key': resource, 'unit_key': grant['unit_key']}}
    if grant['method'] == 'isolated_act':
        context['unit_locator'] = json.loads(grant['payload'])['evidence']['unit_locator']
    return context


def _candidate_grants(db, source, observation, resource):
    rows = db.execute('''SELECT g.* FROM discovery_record_observations o
        JOIN workspace_record_links w ON w.source_id=o.source_id AND w.record_key=o.record_key AND w.revision=o.revision
        JOIN discovery_records r ON r.source_id=w.source_id AND r.record_key=w.record_key AND r.revision=w.revision
        JOIN ingestion_resource_grants g ON g.workspace_id=w.workspace_id AND g.source_id=w.source_id
            AND g.record_key=w.record_key AND g.record_revision=w.revision AND g.resource_key=? AND g.active=1
        WHERE o.source_id=? AND o.observation_id=? ORDER BY g.id LIMIT 17''', (resource, source, observation)).fetchall()
    return rows


def _check_legacy_pair(db, assessment, candidate, kept, payload, lock):
    suffix = ' FOR UPDATE' if lock and hasattr(db, 'raw') else ''
    rows = db.execute('SELECT * FROM worker_jobs WHERE id IN (?,?) ORDER BY id' + suffix, (candidate, kept)).fetchall()
    current = {row['id']: dict(row) for row in rows}
    if current.get(candidate) != assessment.get('candidate_original') or current.get(kept) != assessment.get('representative_original'):
        raise RouteChanged('Duplicate rows changed')
    try:
        pair = (current[candidate], current[kept])
        if (any(row['state'] != 'queued' or row['lease_token'] is not None or row['lease_until'] is not None for row in pair)
                or pair[0]['kind'] != pair[1]['kind'] or pair[0]['kind'] not in ('contest_attach', 'document_link_attach')
                or any(json.loads(row['payload']) != payload for row in pair)):
            raise RouteChanged('Duplicate rows no longer match')
    except (KeyError, TypeError, ValueError) as error:
        raise RouteChanged('Duplicate rows malformed') from error


def _defer(reason):
    return {'disposition': 'deferred', 'reason': reason, 'retirement_authorized': False}
