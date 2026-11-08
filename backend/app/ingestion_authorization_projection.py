"""Connect current owned opening-page evidence to explicit authorization allocations."""
import json

from .document_quality import POLICY_VERSION
from .ingestion_authorizations import retain_authorization_links


def reconcile_owned_authorizations(db, workspace, inputs):
    """Allocate only from accepted opening pages behind the projection's current grant fence."""
    if not isinstance(workspace, dict) or not isinstance(inputs, list) or len(inputs) > 128:
        raise ValueError('Invalid bounded authorization projection input')
    if workspace.get('kind') != 'edition' or workspace.get('identity_state') != 'confirmed':
        return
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
            retain_authorization_links(db, workspace, {**document, 'pages': pages, 'allocation_tables': tables})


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
