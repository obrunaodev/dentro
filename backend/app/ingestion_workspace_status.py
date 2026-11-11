"""Describe v2 extraction from its current association and shared page cache."""
import json

from .document_quality import POLICY_VERSION
from .page_validation_readers import required_policy, selected_pages, resolved_page
from .ingestion_workspace_text import current_validation_complete
from .ingestion_permissions import require_resource_permission
from .ingestion_resources import immutable_input
from .ingestion_routes import RouteChanged
from .ingestion_storage import identifier, transaction
from .linked_resources import normalized_resource_url
from .document_validation_status import validation_status,combine_status


def document_progress(repo, workspace_id, preview=False):
    """Return permitted v2 file status without consulting legacy extraction tables."""
    identifier(workspace_id)
    if type(preview) is not bool:
        raise ValueError('Invalid document preview option')
    with repo.connection() as db:
        rows = db.execute('''SELECT c.*,r.semantic_generation AS latest_semantic FROM contest_resources c
            JOIN ingestion_resource_state r ON r.resource_key=c.resource_key WHERE c.workspace_id=? ORDER BY c.id''',
            (workspace_id,)).fetchall()
    progress = {}
    for row in rows:
        target = json.loads(row['desired_input'])
        expected = {'workspace_id': row['workspace_id'], 'resource_key': row['resource_key'], 'unit_key': row['unit_key']}
        if target.get('context', {}).get('permission') != expected:
            continue
        try:
            with transaction(repo) as db:
                pinned = immutable_input(db, row['resource_key'], target['semantic_generation'])['document']
                try:
                    require_resource_permission(db,target)
                    item=_progress(db,row,target,pinned,preview)
                    state=validation_status(db,row,target,pinned)
                except RouteChanged:
                    item={'extraction_status':'pending','triage_status':None}
                    state=validation_status(db,row,target,pinned,blocked=True)
                if state is not None:item['validation_progress']=state
        except RouteChanged:
            continue
        url = normalized_resource_url(pinned['url'])
        if url in progress:
            # Multiple isolated acts share a URL; one finished unit cannot hide an unfinished unit.
            item = _combine(progress[url], item)
        progress[url] = item
    for item in progress.values():
        if 'validation_progress' in item:
            item['validation_progress']={k:v for k,v in item['validation_progress'].items() if not k.startswith('_')}
    return progress


def _progress(db, row, target, document, preview):
    result = json.loads(row['result']) if row['result'] is not None else {}
    complete = (row['desired_generation'] == row['applied_generation'] and target['semantic_generation'] == row['latest_semantic']
                and result.get('validation', {}).get('stage') == 'complete' and current_validation_complete(db,row,target,document))
    first = None
    if row['unit_key'] == 'whole' and document['media_type'] == 'application/pdf':
        first = _first_page(db, document['sha256'])
    inspected = complete or first is not None
    status = ('extracted' if complete else 'quarantined' if row['state'] == 'failed'
              else 'waiting_vision' if row['state'] == 'waiting' and row['reason'] == 'waiting_agent_verification'
              else 'extracted_partial' if inspected else 'pending')
    item = {'extraction_status': status, 'triage_status': 'inspected' if inspected else None}
    if preview and first is not None:
        item['first_page'] = {'page': 1, 'text': first['text'][:1200], 'engine': first['engine']}
    return item


def _first_page(db, digest):
    policy=required_policy(db,digest)
    if policy is not None:
        decision=selected_pages(db,digest,policy,1,1).get(1)
        if decision is not None and decision['state']=='accepted':
            page=resolved_page(decision)
            return {'text':page['text'],'engine':decision['stage']}
        return None
    rows = db.execute('''SELECT payload,validation,stage FROM document_page_versions
        WHERE digest=? AND policy_version=? AND page=1 ORDER BY CASE stage
        WHEN 'native' THEN 0 WHEN 'layout' THEN 1 WHEN 'ocr' THEN 2 ELSE 3 END''', (digest, POLICY_VERSION)).fetchall()
    for row in rows:
        check, page = json.loads(row['validation']), json.loads(row['payload'])
        if check.get('accepted') is True and page.get('page') == 1 and isinstance(page.get('text'), str):
            return {'text': page['text'], 'engine': row['stage']}
    return None


def _combine(left, right):
    statuses = {left['extraction_status'], right['extraction_status']}
    for status in ('quarantined', 'waiting_vision', 'pending', 'extracted_partial', 'extracted'):
        if status in statuses:
            result = {**left, **right, 'extraction_status': status}
            result['triage_status'] = 'inspected' if left['triage_status'] is not None and right['triage_status'] is not None else None
            if 'validation_progress' in left and 'validation_progress' in right:
                result['validation_progress']=combine_status(left['validation_progress'],right['validation_progress'])
            return result
