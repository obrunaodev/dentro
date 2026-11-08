"""Connect current owned opening-page evidence to explicit authorization allocations."""
import json
from datetime import datetime

from .document_quality import POLICY_VERSION
from .ingestion_authorizations import _allocation_passages, _document_notice, _refresh_allocation, retain_authorization_links
from .ingestion_storage import lock_workspace_plan, workspace_plan


def authorization_claim_snapshot(repo, workspace, inputs, clock):
    """Read current institution claims referenced by confirmed owned opening pages."""
    if (not isinstance(workspace, dict) or not isinstance(inputs, list) or len(inputs) > 128
            or not isinstance(clock, datetime) or clock.tzinfo is None):
        raise ValueError('Invalid bounded authorization claim snapshot')
    if workspace.get('kind') != 'edition' or workspace.get('identity_state') != 'confirmed' or workspace.get('institution_id') is None:
        return []
    from .ingestion_authorization_claims import current_authorization_claims
    from .ingestion_record_context import evidence_context
    from .ingestion_routes import RouteChanged, capture_routes
    from .ingestion_storage import transaction
    from .notice_details import canonical_notice_id
    with repo.connection() as db:
        if db.execute('SELECT 1 FROM workspace_authorizations WHERE institution_id=? LIMIT 1',
                      (workspace['institution_id'],)).fetchone() is None:
            return []
    references = set()
    for association in inputs:
        document = association['fact_document']
        if document['media_type'] != 'application/pdf' or association['unit_key'] != 'whole':
            continue
        pages = []
        with repo.connection() as db:
            for dependency in sorted(association['fact_dependencies'], key=lambda item: item['page'])[:8]:
                row = db.execute('''SELECT payload,validation FROM document_page_versions
                    WHERE digest=? AND policy_version=? AND page=? AND stage=?''',
                    (document['sha256'], POLICY_VERSION, dependency['page'], dependency['stage'])).fetchone()
                if row is not None and json.loads(row['validation']).get('accepted') is True:
                    pages.append({**json.loads(row['payload']), 'validation': {'accepted': True}})
        if pages and pages[0]['page'] == 1:
            owned = {**document, 'pages': pages}
            if _document_notice(workspace, owned) == canonical_notice_id(workspace['notice_id']):
                references.update(passage['reference'] for passage in _allocation_passages(owned))
    if len(references) > 8:
        return []
    snapshots = []
    for reference in sorted(references):
        current = current_authorization_claims(repo, workspace['institution_id'], reference, clock)
        if current['state'] != 'available':
            continue
        for claim in current['claims']:
            try:
                context = evidence_context(repo, claim['source_id'], claim['record_key'], claim['record_revision'], read_only=True)
                with transaction(repo) as db:
                    fence = capture_routes(db, ['shared-resources', 'source:' + claim['source_id']], 'v2')
                snapshots.append({'claim': claim, 'context': context, 'fence': fence})
            except (RouteChanged, ValueError):
                continue
            if len(snapshots) > 8:
                return []
    return snapshots


def reconcile_owned_authorizations(db, workspace, inputs, claims=(), eligible=True):
    """Allocate only from accepted opening pages behind the projection's current grant fence."""
    if not isinstance(workspace, dict) or not isinstance(inputs, list) or len(inputs) > 128 or type(eligible) is not bool:
        raise ValueError('Invalid bounded authorization projection input')
    if workspace.get('kind') != 'edition':
        return
    previous = db.execute('''SELECT DISTINCT a.id,a.workspace_id FROM authorization_editions e
        JOIN workspace_authorizations a ON a.id=e.authorization_id WHERE e.workspace_id=?''', (workspace['id'],)).fetchall()
    if previous:
        lock_workspace_plan(db, workspace_plan(db, [workspace['id'], *{row['workspace_id'] for row in previous}]))
    db.execute('DELETE FROM authorization_editions WHERE workspace_id=?', (workspace['id'],))
    if not eligible or workspace.get('identity_state') != 'confirmed':
        inputs = []
    resources = db.execute('''SELECT COUNT(DISTINCT resource_key) FROM (
        SELECT resource_key FROM contest_resources WHERE workspace_id=? UNION
        SELECT resource_key FROM ingestion_resource_grants WHERE workspace_id=? AND active=1
        ) owned''', (workspace['id'], workspace['id'])).fetchone()[0]
    # An additional, even still-pending amendment may change the vacancies.
    # Do not infer exhaustion from the opening alone in that situation.
    numeric_claims = claims if resources == 1 else ()
    for association in inputs:
        document = association['fact_document']
        if document['media_type'] != 'application/pdf':
            continue
        pages = []
        tables = []
        for dependency in sorted(association['fact_dependencies'], key=lambda item: item['page'])[:8]:
            row = db.execute('''SELECT payload,validation FROM document_page_versions
                WHERE digest=? AND policy_version=? AND page=? AND stage=?''',
                (document['sha256'], POLICY_VERSION, dependency['page'], dependency['stage'])).fetchone()
            if row is None:
                continue
            validation = json.loads(row['validation'])
            if validation.get('accepted') is True:
                pages.append({**json.loads(row['payload']), 'validation': validation})
                fact = db.execute('''SELECT payload FROM ingestion_page_facts WHERE association_id=? AND generation=?
                    AND policy_version=? AND page=? AND stage=?''',
                    (association['id'], association['desired_generation'], association['fact_policy_version'],
                     dependency['page'], dependency['stage'])).fetchone()
                if fact is not None:
                    payload = json.loads(fact['payload'])
                    if payload.get('fact_context', {}).get('fingerprint') == association['fact_context']:
                        tables.extend(payload.get('allocation_tables', []))
        if pages and pages[0]['page'] == 1 and association['unit_key'] == 'whole':
            retain_authorization_links(db, workspace, {**document, 'pages': pages, 'allocation_tables': tables}, numeric_claims)
    for row in previous:
        _refresh_allocation(db, row['id'], row['workspace_id'])


def request_authorization_readmission(db, repo, workspace, context):
    """Repair a retained missing order reference through ordinary identity-aware admission."""
    from .ingestion_admission import admission_decision
    from .ingestion_routes import capture_routes
    from .ingestion_storage import identity
    from .job_queue import JobQueue
    if not isinstance(workspace, dict) or not isinstance(context, dict):
        raise ValueError('Invalid authorization readmission context')
    if workspace.get('kind') != 'authorization' or workspace.get('authorization_reference') is not None:
        return
    decision = admission_decision(context)
    if (decision['action'] != 'admit' or decision['kind'] != 'authorization'
            or decision['authorization_reference'] is None):
        return
    key = 'authorization-reference:' + identity({'source': context['source_id'],
        'record': context['record_key'], 'revision': context['record_revision'],
        'reference': decision['authorization_reference'], 'reader': context['reader_revision']})
    if db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?', (key,)).fetchone() is not None:
        return
    fence = capture_routes(db, ['shared-resources', 'source:' + context['source_id']], 'v2')
    JobQueue(repo).enqueue('ingestion_admission', key,
        {'source_id': context['source_id'], 'record_key': context['record_key'],
         'record_revision': context['record_revision'], '_ingestion_fence': fence}, transaction=db)
