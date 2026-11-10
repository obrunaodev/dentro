"""Authorize only a fully inspected linked act under its current source evidence."""
import json

from .document_quality import POLICY_VERSION
from .ingestion_inventory import _retain_grant, _retain_inventory_item, _schedule_owned_work
from .ingestion_lead_proof import verified_lead
from .ingestion_linked_act_relationship import recorded_homologation
from .ingestion_linked_act_verification import verify_linked_final_act
from .ingestion_resources import register_resource, store_version
from .ingestion_routes import RouteChanged
from .ingestion_storage import canonical_workspace, locked_row


def _verification(db, context, workspace, document, relation):
    inspection = context.get('inspection')
    if not isinstance(inspection, dict) or recorded_homologation(context, workspace['notice_id'], relation['link']) != relation:
        return None
    lead = verified_lead(db, context, workspace)
    issuer = lead['identity']['issuer']
    names = list(dict.fromkeys(name for name in (issuer.get('name'), issuer.get('operative_name')) if isinstance(name, str)))
    meta = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                      (document['sha256'], POLICY_VERSION)).fetchone()
    if meta is None or not 1 <= meta['total_pages'] <= 8:
        return None
    rows = db.execute("""SELECT payload,validation FROM document_page_versions WHERE digest=? AND policy_version=?
        AND stage='layout' ORDER BY page""", (document['sha256'], POLICY_VERSION)).fetchall()
    pages = [{**json.loads(row['payload']), 'validation': json.loads(row['validation'])} for row in rows]
    from .page_validation_readers import required_policy,selected_pages,resolved_page
    policy=required_policy(db,document['sha256'])
    if policy is not None:
        decisions=selected_pages(db,document['sha256'],policy,1,meta['total_pages'])
        if len(decisions)!=meta['total_pages'] or any(p['state']!='accepted' or p['stage']!='layout' for p in decisions.values()):
            return None
        pages=[resolved_page(decisions[number]) for number in range(1,meta['total_pages']+1)]
    from .ingestion_lead_proof import native_preview_pages
    opening = '\n'.join(page['text'] for page in native_preview_pages(db, lead, context))
    return verify_linked_final_act(document, pages, meta['total_pages'], workspace['notice_id'], names, opening)


def retain_linked_act(db, repo, job, context):
    """Create a narrow unit grant only after independently checking every page and current context."""
    from .ingestion_linked_act_preview import _require_preview
    _require_preview(db, job, context)
    preview = job['payload']['linked_act']
    workspace = json.loads(locked_row(db, 'contest_workspaces', 'id', preview['workspace_id'])['payload'])
    document, relation = preview['document'], preview['proof']
    verified = _verification(db, context, workspace, document, relation)
    if verified is None:
        return False
    resource = register_resource(repo, context['source_id'], document['url'], connection=db)
    state = locked_row(db, 'ingestion_resource_state', 'resource_key', resource)
    current = db.execute('SELECT digest FROM resource_versions WHERE resource_key=? AND revision=?',
                         (resource, state['raw_revision'])).fetchone()
    if current is not None and current['digest'] != document['sha256']:
        return False
    version = store_version(db, resource, document) if current is None else {'raw_revision': state['raw_revision']}
    unit = {**verified['unit'], 'resource_key': resource, 'raw_revision': version['raw_revision'], 'page_stage': 'layout'}
    evidence = {'unit_locator': unit, 'linked_act': {'relation': relation, 'verification': verified, 'scan_id': preview['scan_id'], 'ordinal': preview['ordinal'], 'original_scope': {
        'status': workspace.get('status'), 'catalog_decision': workspace.get('catalog_decision') or {}}}}
    db.execute("UPDATE ingestion_container_links SET state='owned',reason='linked_act_verified' WHERE scan_id=? AND ordinal=?",
               (preview['scan_id'], preview['ordinal']))
    grant = _retain_grant(db, context, workspace, resource, unit['unit_key'], 'isolated_act', evidence, document['url'])
    record = {**context['record'], 'title': relation['title'], 'published_at': verified['publication']['date'],
              'field_evidence': {'published_at': {'document': document, 'publication': verified['publication']}}}
    _retain_inventory_item(db, workspace, record, resource, unit['unit_key'], document['url'], grant)
    _schedule_owned_work(db, repo, context, workspace, resource, unit['unit_key'], grant, evidence, 'isolated_act', document['url'])
    return True


def linked_act_permission_current(db, grant, proof, context, unit):
    """Recheck attachment, exact bytes, issuer and unit against the current inspection."""
    evidence = proof['evidence']
    linked = evidence.get('linked_act')
    if (not isinstance(linked, dict) or set(linked) != {'relation', 'verification', 'scan_id', 'ordinal', 'original_scope'}
            or evidence.get('unit_locator') != unit or not isinstance(unit, dict)):
        return False
    row = db.execute('''SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=?
        AND record_revision=? AND state='verified' ''', (grant['source_id'], grant['record_key'], grant['record_revision'])).fetchone()
    publisher = db.execute('SELECT payload FROM registry_sources WHERE id=?', (proof['registry_id'],)).fetchone()
    workspace_id = canonical_workspace(db, grant['workspace_id'])
    workspace_row = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace_id,)).fetchone()
    if row is None or publisher is None or workspace_row is None or workspace_id != grant['workspace_id']:
        return False
    context = {**context, 'inspection': json.loads(row['payload']), 'publisher': json.loads(publisher['payload'])}
    workspace = json.loads(workspace_row['payload'])
    from .ingestion_container_reuse import container_signature
    scan = db.execute('''SELECT scan.*,marker.fingerprint,link.state AS link_state,link.payload AS link_payload
        FROM ingestion_container_scans scan JOIN ingestion_container_contexts marker ON marker.scan_id=scan.id
        JOIN ingestion_container_links link ON link.scan_id=scan.id AND link.ordinal=? WHERE scan.id=?''',
        (linked['ordinal'], linked['scan_id'])).fetchone()
    if (scan is None or scan['workspace_id'] != workspace_id or scan['source_id'] != grant['source_id']
            or scan['record_key'] != grant['record_key'] or scan['record_revision'] != grant['record_revision']
            or scan['digest'] != context['inspection']['sha256'] or scan['link_state'] != 'owned'
            or json.loads(scan['link_payload']) != linked['relation']['link']):
        return False
    if scan['fingerprint'] != container_signature(context, workspace):
        from .ingestion_work_policy import document_work_scope
        original = linked['original_scope']
        if (not isinstance(original, dict) or set(original) != {'status', 'catalog_decision'}
                or document_work_scope(db, workspace, proof['url'], grant['unit_key']) != 'legal_update'
                or scan['fingerprint'] != container_signature(context, {**workspace, **original})):
            return False
    version = db.execute('''SELECT version.payload,version.digest,state.raw_revision FROM ingestion_resource_state state
        JOIN resource_versions version ON version.resource_key=state.resource_key AND version.revision=state.raw_revision
        WHERE state.resource_key=?''', (grant['resource_key'],)).fetchone()
    if version is None or version['raw_revision'] != unit.get('raw_revision'):
        return False
    document = json.loads(version['payload'])
    if document.get('url') != proof['url'] or version['digest'] != document.get('sha256'):
        return False
    try:
        from .ingestion_pdf import archived_pdf_path
        archived_pdf_path(document)
        current = _verification(db, context, workspace, document, linked['relation'])
    except (RouteChanged, KeyError, ValueError):
        return False
    if current is None or current != linked['verification']:
        return False
    expected = {**current['unit'], 'resource_key': grant['resource_key'], 'raw_revision': version['raw_revision'], 'page_stage': 'layout'}
    return unit == expected and grant['unit_key'] == unit['unit_key']


def invalidate_changed_linked_act(db, repo, job, grant, proof, context):
    """Withdraw stale act evidence and request a new catalog decision after replacement bytes arrive."""
    linked = proof['evidence']['linked_act']
    state = db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?',
                       (grant['resource_key'],)).fetchone()
    if state is None or state['raw_revision'] == proof['evidence']['unit_locator']['raw_revision']:
        return False
    from .job_queue import verify_lease
    verify_lease(db, job)
    current = db.execute('SELECT active,payload FROM ingestion_resource_grants WHERE id=?', (grant['id'],)).fetchone()
    if current is None or current['payload'] != grant['payload']:
        return True
    newly_withdrawn = current['active'] == 1
    if newly_withdrawn:
        updated = db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE id=? AND active=1 AND payload=? RETURNING id',
                             (grant['id'], grant['payload'])).fetchone()
        if updated is None:
            return True
        db.execute("""UPDATE ingestion_container_links SET state='unresolved',reason='linked_act_bytes_changed_requires_reinspection'
            WHERE scan_id=? AND ordinal=? AND state='owned'""", (linked['scan_id'], linked['ordinal']))
    else:
        link = db.execute('SELECT state,reason FROM ingestion_container_links WHERE scan_id=? AND ordinal=?',
                          (linked['scan_id'], linked['ordinal'])).fetchone()
        if link is None or link['state'] != 'unresolved' or not isinstance(link['reason'], str) or not (link['reason'].startswith('linked_act_')
                                                                   or link['reason'] == 'inspection_budget_exhausted'):
            return True
    if context is not None:
        from .ingestion_routes import capture_routes
        from .ingestion_linked_act_preview import request_changed_linked_act_preview
        try:
            version = db.execute('SELECT payload FROM resource_versions WHERE resource_key=? AND revision=?',
                                 (grant['resource_key'], state['raw_revision'])).fetchone()
            if version is not None:
                fence = capture_routes(db, ['shared-resources', 'source:' + context['source_id']], 'v2')
                request_changed_linked_act_preview(db, repo, {**context, 'fence': fence}, grant, proof,
                                                   json.loads(version['payload']), state['raw_revision'])
        except RouteChanged:
            pass
    if newly_withdrawn:
        db.execute("""INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
            ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1""",
            (grant['workspace_id'],))
    return True
