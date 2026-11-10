"""Admit and authorize only a current explicitly identified opening-PDF preview."""
import json
import time

from .catalog_window import catalog_window
from .ingestion_inventory import _retain_grant, _retain_inventory_item, _schedule_owned_work
from .ingestion_lead_proof import POLICY, PROOF_KIND, lead_fingerprint, verified_lead
from .ingestion_resources import register_resource, store_version
from .ingestion_routes import RouteChanged, capture_routes, guard_routes
from .ingestion_storage import canonical_workspace, encode, identity, locked_row, try_lock_admission_pool, lock_workspace_plan, transaction, workspace_plan
from .job_queue import JobQueue, verify_lease


def lead_decision(context):
    """Keep hierarchy candidates pending until a typed native opening identity is available."""
    inspection = context.get('inspection')
    proof = None if inspection is None else inspection.get('lead_pdf')
    if (not isinstance(proof, dict) or proof.get('proof_kind') != PROOF_KIND
            or type(proof.get('policy')) is not int or proof['policy'] != POLICY or proof.get('stage') != 'verified'):
        return {'action': 'inspect', 'reason': 'opening_pdf_identity_unconfirmed'}
    identity = proof['identity']
    published = identity['published_on'] if identity['published_on'] is not None else proof['link']['published_on']
    if published is not None and published < catalog_window()['from_date']:
        return {'action': 'exclude', 'reason': 'original_publication_before_window'}
    citation = ({**proof['document'], **identity['publication']} if identity['published_on'] is not None else {
        'url': inspection['url'], 'sha256': inspection['sha256'], 'archive_key': inspection['archive_key'],
        'passage': proof['link']['row_text'], 'row_locator': proof['link']['row_locator']})
    return {'action': 'admit', 'kind': 'edition', 'notice_id': identity['notice_id'],
            'original_published_at': published, 'original_publication_evidence': citation if published else None,
            'authorization_reference': None, 'lead_identity_evidence': {
                'proof_kind': PROOF_KIND, 'policy': POLICY, 'document': proof['document'],
                'header': identity['header'], 'issuer': identity['issuer']}}


def lead_employer(db, context, notice):
    """Resolve the separately proven operative employer without rewriting the original listing record."""
    from .ingestion_employers import resolve_employer
    proof = verified_lead(db, context)
    return resolve_employer(db, context['publisher'],
                            {**context['record'], 'institution': proof['identity']['issuer']['name']}, notice)


def retain_lead_inventory(db, repo, job, context, workspace):
    """Adopt the exact preview bytes only after identity verification and retain their current permission proof."""
    proof = verified_lead(db, context, workspace)
    document, url = proof['document'], proof['link']['url']
    resource = register_resource(repo, context['source_id'], url, connection=db)
    state = locked_row(db, 'ingestion_resource_state', 'resource_key', resource)
    current = db.execute('SELECT digest,payload FROM resource_versions WHERE resource_key=? AND revision=?',
                         (resource, state['raw_revision'])).fetchone()
    if current is not None and current['digest'] != document['sha256']:
        _request_current_preview(db, job, context, workspace, resource, json.loads(current['payload']))
        return False
    if current is None:
        store_version(db, resource, document)
    evidence = {'lead_pdf': {'proof_kind': PROOF_KIND, 'policy': POLICY, 'fingerprint': lead_fingerprint(proof)}}
    grant = _retain_grant(db, context, workspace, resource, 'whole', 'container', evidence, url)
    record = {**context['record'], 'title': proof['link']['row_text'],
              'published_at': workspace['original_published_at'],
              'field_evidence': {'published_at': workspace['identity_evidence'].get('original_publication')}}
    _retain_inventory_item(db, workspace, record, resource, 'whole', url, grant)
    _schedule_owned_work(db, repo, context, workspace, resource, 'whole', grant, evidence, 'container', url)
    return True


def lead_permission_current(db, grant, proof, context):
    """Bind a container permission subtype to current row, native receipt, issuer and canonical edition."""
    supplied = proof['evidence']['lead_pdf']
    if (not isinstance(supplied, dict) or set(supplied) != {'proof_kind', 'policy', 'fingerprint'}
            or supplied['proof_kind'] != PROOF_KIND or type(supplied['policy']) is not int or supplied['policy'] != POLICY):
        return False
    row = db.execute('''SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=?
        AND record_revision=? AND state='verified' ''', (grant['source_id'], grant['record_key'], grant['record_revision'])).fetchone()
    if row is None:
        return False
    workspace_id = canonical_workspace(db, grant['workspace_id'])
    workspace = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace_id,)).fetchone()
    if workspace is None:
        return False
    context = {**context, 'inspection': json.loads(row['payload'])}
    publisher = db.execute('SELECT payload FROM registry_sources WHERE id=?', (context['registry_id'],)).fetchone()
    context['publisher'] = json.loads(publisher['payload'])
    try:
        current = verified_lead(db, context, json.loads(workspace['payload']))
    except RouteChanged:
        return False
    raw = db.execute('''SELECT version.digest FROM ingestion_resource_state state JOIN resource_versions version
        ON version.resource_key=state.resource_key AND version.revision=state.raw_revision WHERE state.resource_key=?''',
        (grant['resource_key'],)).fetchone()
    if raw is None or raw['digest'] != current['document']['sha256']:
        return False
    return current['document']['url'] == proof['url'] and lead_fingerprint(current) == supplied['fingerprint']


def request_changed_lead_admission(repo, job, grant):
    """Requalify newly archived same-URL bytes before any old edition can materialize them."""
    from .ingestion_record_context import evidence_context, require_record_context
    context = evidence_context(repo, grant['source_id'], grant['record_key'], grant['record_revision'])
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        require_record_context(db, context)
        lead = verified_lead(db, context)
        try_lock_admission_pool(db)
        workspace = canonical_workspace(db, grant['workspace_id'])
        lock_workspace_plan(db, workspace_plan(db, [workspace]))
        suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
        current = db.execute('SELECT active,payload FROM ingestion_resource_grants WHERE id=?' + suffix,
                             (grant['id'],)).fetchone()
        if current is None or current['active'] != 1 or current['payload'] != grant['payload']:
            return True
        state = locked_row(db, 'ingestion_resource_state', 'resource_key', grant['resource_key'])
        raw = db.execute('SELECT digest FROM resource_versions WHERE resource_key=? AND revision=?',
                         (grant['resource_key'], state['raw_revision'])).fetchone()
        if raw is None or raw['digest'] == lead['document']['sha256']:
            return False
        fence = capture_routes(db, ['shared-resources', 'source:' + grant['source_id']], 'v2')
        token = identity({'source': grant['source_id'], 'record': grant['record_key'],
                          'record_revision': grant['record_revision'], 'raw_revision': state['raw_revision'],
                          'resource': grant['resource_key'], 'fence': fence})
        payload = {'source_id': grant['source_id'], 'record_key': grant['record_key'],
                   'record_revision': grant['record_revision'], '_ingestion_fence': fence, 'inspection_purpose': 'container'}
        prior = db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?', ('lead_current:' + token,)).fetchone()
        if prior is None:
            JobQueue(repo).enqueue('ingestion_admission', 'lead_current:' + token, payload, transaction=db)
            from .ingestion_hierarchy_invalidation import _dirty_workspace
            _dirty_workspace(db, grant['source_id'], workspace)
            db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1')
        verify_lease(db, job)
        return True


def lead_handoff_pending(db):
    """Wait only for cheap current-byte handoff and retraction, never native PDF processing."""
    from .repository import LocalRepository
    tag = LocalRepository._json_field(db, 'grant_row.payload', 'evidence', 'lead_pdf', 'proof_kind')
    return db.execute('''SELECT 1 FROM worker_jobs job JOIN ingestion_resource_handoffs handoff
        ON job.job_key='resource_materialize:' || handoff.resource_key
        JOIN ingestion_resource_state state ON state.resource_key=handoff.resource_key
        JOIN ingestion_handoff_semantics semantic ON semantic.resource_key=handoff.resource_key
        WHERE job.kind='ingestion_materialize' AND job.state IN ('queued','running','dead')
        AND handoff.desired_raw=state.raw_revision
        AND (handoff.applied_raw<handoff.desired_raw OR semantic.applied_generation<semantic.desired_generation)
        AND EXISTS (SELECT 1 FROM ingestion_resource_grants grant_row
            JOIN discovery_records record ON record.source_id=grant_row.source_id AND record.record_key=grant_row.record_key
            WHERE grant_row.resource_key=handoff.resource_key AND grant_row.active=1 AND grant_row.method='container'
            AND record.revision=grant_row.record_revision AND ''' + tag + '=? ) LIMIT 1', (PROOF_KIND,)).fetchone() is not None


def invalidate_lead_handoff(db, resource):
    """Fence a publisher snapshot as soon as current lead-owned bytes require cheap retraction."""
    from .repository import LocalRepository
    tag = LocalRepository._json_field(db, 'grant_row.payload', 'evidence', 'lead_pdf', 'proof_kind')
    row = db.execute('''SELECT 1 FROM ingestion_resource_grants grant_row JOIN discovery_records record
        ON record.source_id=grant_row.source_id AND record.record_key=grant_row.record_key
        WHERE grant_row.resource_key=? AND grant_row.active=1 AND grant_row.method='container'
        AND record.revision=grant_row.record_revision AND ''' + tag + '=? LIMIT 1', (resource, PROOF_KIND)).fetchone()
    if row is not None:
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        db.execute('SELECT revision FROM catalog_state WHERE id=1' + suffix).fetchone()
        db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1')
        # The shared epoch fences both changed source proofs and changed lead-PDF bytes.
        db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')


def _request_current_preview(db, job, context, workspace, resource, document):
    from .ingestion_inspection import _requeue
    previous = context['inspection']
    lead = previous['lead_pdf']
    pending = {key: value for key, value in lead.items() if key not in ('native', 'identity')}
    payload = {**previous, 'lead_stage': 'pdf', 'lead_pdf': {**pending, 'stage': 'fetched', 'document': document}}
    db.execute("UPDATE ingestion_inspection_evidence SET state='fetched',payload=?,updated_at=? WHERE source_id=? AND record_key=? AND record_revision=?",
               (encode(payload), int(time.time()), context['source_id'], context['record_key'], context['record_revision']))
    db.execute('''UPDATE ingestion_resource_grants SET active=0 WHERE workspace_id=? AND resource_key=?
        AND source_id=? AND record_key=? AND method='container' ''',
        (workspace['id'], resource, context['source_id'], context['record_key']))
    db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
        ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''', (workspace['id'],))
    payload = {**job['payload'], 'inspection_purpose': 'container'}
    db.execute('UPDATE worker_jobs SET payload=? WHERE id=?', (encode(payload), job['id']))
    _requeue(db, job, 'ingestion_inspection_cpu')
