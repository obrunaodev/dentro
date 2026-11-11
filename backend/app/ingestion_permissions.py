"""Recheck independent ownership proofs before a controlled association reads or applies text."""
import json

from .ingestion_authority import qualified_definition
from .ingestion_record_context import require_record_context
from .ingestion_routes import RouteChanged, guard_routes


def require_resource_permission(db, target):
    """Accept one current proof for this concurso/unit without borrowing another concurso's grant."""
    if not isinstance(target, dict) or not isinstance(target.get('context'), dict):
        raise ValueError('Invalid permission target')
    context = target['context']
    permission = context.get('permission')
    if not isinstance(permission, dict) or 'workspace_id' not in permission:
        # Storage primitives also serve explicit migration fixtures; v2 consumers use qualified permissions.
        return
    workspace, resource, unit = (permission[name] for name in ('workspace_id', 'resource_key', 'unit_key'))
    projection = None
    if 'semantic_generation' in target:
        semantic = db.execute('SELECT payload FROM resource_semantics WHERE resource_key=? AND generation=?',
                              (resource, target['semantic_generation'])).fetchone()
        if semantic is not None:
            projection = json.loads(semantic['payload'])
            from .ingestion_html import current_html_projection
            if projection.get('kind') == 'declared_html_body' and not current_html_projection(projection):
                raise RouteChanged('Owned HTML decoding requires requalification')
    rows = db.execute('''SELECT * FROM ingestion_resource_grants WHERE workspace_id=? AND resource_key=?
        AND unit_key=? AND active=1 ORDER BY id''', (workspace, resource, unit)).fetchall()
    for row in rows:
        if _current_grant(db, row, context):
            if projection is not None and projection.get('kind') == 'declared_html_body':
                proof = json.loads(row['payload'])
                publisher = json.loads(db.execute('SELECT payload FROM registry_sources WHERE id=?',
                                       (proof['registry_id'],)).fetchone()[0])
                declared = qualified_definition(publisher)['config'].get('document', {})
                if projection.get('selector') != {'tag': declared.get('html_tag'), 'class': declared.get('html_class')}:
                    continue
            return
    raise RouteChanged('No current official ownership evidence authorizes this concurso/resource unit')


def _current_grant(db, grant, context):
    proof = json.loads(grant['payload'])
    publisher = db.execute('SELECT payload FROM registry_sources WHERE id=?', (proof['registry_id'],)).fetchone()
    record = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?',
                         (grant['source_id'], grant['record_key'])).fetchone()
    if publisher is None or record is None or record['revision'] != grant['record_revision']:
        return False
    publisher, record = json.loads(publisher['payload']), json.loads(record['payload'])
    if grant['method'] != context['ownership']:
        return False
    linked_act = grant['method'] == 'isolated_act' and 'linked_act' in proof['evidence']
    annex_act = grant['method'] == 'isolated_act' and 'gazette_annex' in proof['evidence']
    if grant['method']=='isolated_act' and not linked_act and not annex_act:
        closing=context.get('unit_locator',{}).get('closing_evidence')
        if closing is not None:
            from .ingestion_gazette_validation import require_act_closing
            try:
                require_act_closing(db,record['boundary_evidence']['sha256'],closing)
            except RouteChanged:
                return False
    if grant['method'] == 'isolated_act' and not linked_act and not annex_act:
        if record.get('unit_locator') != context.get('unit_locator') or record.get('boundary_evidence', {}).get('confirmed') is not True:
            return False
    elif grant['method'] == 'container':
        inspection = proof['evidence'].get('inspection')
        if 'auxiliary_event' in proof['evidence']:
            if set(proof['evidence']) != {'auxiliary_event'}:
                return False
        elif 'lead_pdf' in proof['evidence']:
            if set(proof['evidence']) != {'lead_pdf'}:
                return False
        elif proof['evidence'].get('gazette_publication') is True:
            document = qualified_definition(publisher)['config'].get('document', {})
            if (publisher['kind'] != 'gazette' or record['record_type'] != 'publication'
                    or document.get('isolated') is not True or not (document.get('html_class') or document.get('html_tag'))
                    or record['url'] != proof['url'] or proof['evidence'].get('record_locator') != record['record_locator']
                    or not any(link['url'] == proof['url'] for link in record['observed_links'])):
                return False
        elif inspection is None:
            if record.get('document_url') != proof['url']:
                return False
    checked = {'registry_id': proof['registry_id'], 'source_id': grant['source_id'], 'record_key': grant['record_key'],
        'record_revision': grant['record_revision'], 'reader_revision': proof['reader_revision'],
        'record': record, 'definition': qualified_definition(publisher), 'publisher': publisher}
    try:
        require_record_context(db, checked)
        if publisher['kind'] == 'organizer':
            from .ingestion_employers import employer_evidence_current
            employer = proof.get('employer')
            if employer is None or not employer_evidence_current(db, {'institution_id': employer['organization_id'],
                                                                    'identity_evidence': {'employer': employer}}):
                return False
    except RouteChanged:
        return False
    if grant['method'] == 'container' and 'auxiliary_event' in proof['evidence']:
        from .ingestion_auxiliary_inventory import auxiliary_grant_current
        try:
            if not auxiliary_grant_current(db, grant, proof, checked):
                return False
        except (RouteChanged, ValueError):
            return False
    if annex_act:
        from .ingestion_annex_inventory import annex_permission_current
        if not annex_permission_current(db, grant, proof, checked, context.get('unit_locator')):
            return False
    if linked_act:
        from .ingestion_linked_act_grant import linked_act_permission_current
        if not linked_act_permission_current(db, grant, proof, checked, context.get('unit_locator')):
            return False
    if grant['method'] == 'container' and 'lead_pdf' in proof['evidence']:
        from .ingestion_lead_admission import lead_permission_current
        if not lead_permission_current(db, grant, proof, checked):
            return False
    if grant['method'] == 'container' and proof['evidence'].get('inspection') is not None:
        if not _inspected_link_current(db, grant, proof, proof['evidence']['inspection']):
            return False
    suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
    current = db.execute('SELECT active,payload FROM ingestion_resource_grants WHERE id=?' + suffix, (grant['id'],)).fetchone()
    return current['active'] == 1 and current['payload'] == grant['payload']


def _inspected_link_current(db, grant, proof, inspection):
    row = db.execute('''SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=?
        AND record_revision=? AND state='verified' ''',
        (grant['source_id'], grant['record_key'], grant['record_revision'])).fetchone()
    if row is None:
        return False
    current = json.loads(row['payload'])
    ordinal = inspection['ordinal']
    links = current.get('links', [])
    from .ingestion_encoding_context import current_inspection
    if not (current_inspection(current) and current['sha256'] == inspection['sha256'] and current['url'] == inspection['url']
            and current.get('encoding_evidence') is not None
            and current['encoding_evidence'] == inspection.get('encoding_evidence')
            and current['reader_revision'] == proof['reader_revision'] and type(ordinal) is int and 0 <= ordinal < len(links)
            and links[ordinal] == inspection['link'] and links[ordinal]['url'] == proof['url']):
        return False
    from .ingestion_storage import canonical_workspace
    from .ingestion_container import link_relationship
    workspace = canonical_workspace(db, grant['workspace_id'])
    payload = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0])
    return link_relationship(links[ordinal], payload.get('notice_id'))[0] == 'owned'


def require_fetch_permission(db, context, resource_key, url):
    """Fence a download against the exact current record-qualified grant used for its request."""
    if not isinstance(context, dict):
        raise ValueError('Download requires its verified ownership context')
    guard_routes(db, 'ingestion_fetch', {'source_id': context['source_id'], '_ingestion_fence': context['permission_fence']})
    if 'edition_request_id' in context:
        from .ingestion_edition_acquisition import require_edition_permission
        require_edition_permission(db, context, resource_key, url)
        return
    if not isinstance(context.get('grant_id'), str):
        raise ValueError('Download requires its verified ownership context')
    require_record_context(db, context)
    grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE id=?', (context['grant_id'],)).fetchone()
    if (grant is None or grant['active'] != 1 or grant['resource_key'] != resource_key
            or grant['record_revision'] != context['record_revision'] or grant['source_id'] != context['source_id']
            or grant['record_key'] != context['record_key'] or json.loads(grant['payload'])['url'] != url):
        raise RouteChanged('The exact file permission was revoked or superseded')
    from .ingestion_work_policy import document_work_scope
    workspace = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (grant['workspace_id'],)).fetchone()
    if workspace is None or document_work_scope(db, json.loads(workspace['payload']), url, grant['unit_key']) == 'none':
        raise RouteChanged('Closed or excluded concurso does not authorize this document acquisition')
    evidence = json.loads(grant['payload'])['evidence']
    unit = evidence.get('unit_locator') if 'linked_act' in evidence or 'gazette_annex' in evidence else context['record'].get('unit_locator')
    if not _current_grant(db, grant, {'ownership': grant['method'], **(
            {'unit_locator': unit} if grant['method'] == 'isolated_act' else {})}):
        raise RouteChanged('The exact file relationship is no longer supported by official evidence')
