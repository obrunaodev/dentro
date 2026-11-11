"""Inventory only files positively linked by an admitted record or isolated official act."""
import json
import re
import time

from collectors.banks import normalized, public_url
from .ingestion_fetch import request_fetch
from .ingestion_resources import register_resource
from .ingestion_storage import encode, identity
from .ingestion_work import request_association
from .ingestion_work_policy import TERMINAL, document_work_scope


def retain_record_inventory(db, repo, context, workspace):
    """Commit evidenced inventory, permissions and required download/apply work together."""
    if not isinstance(context, dict) or not isinstance(workspace, dict) or workspace.get('ingestion_version') != 2:
        raise ValueError('Inventory requires an admitted v2 workspace and verified record context')
    record = context['record']
    if context['publisher']['kind'] == 'organizer' and 'organizer_link' not in workspace['identity_evidence'].get('employer', {}):
        return []
    if context['definition']['config'].get('record_reader', {}).get('mode') == 'auxiliary_event':
        from .ingestion_auxiliary_inventory import retain_auxiliary_inventory
        return retain_auxiliary_inventory(db, repo, context, workspace)
    unit = record.get('unit_locator')
    if unit is not None:
        if record.get('boundary_evidence', {}).get('confirmed') is not True:
            raise ValueError('An unresolved act cannot own an edition unit')
        resource, unit_key = unit['resource_key'], unit['unit_key']
        version = db.execute('SELECT payload FROM resource_versions WHERE resource_key=? AND revision=?',
                             (resource, unit['raw_revision'])).fetchone()
        if version is None:
            raise ValueError('Act inventory requires its pinned edition bytes')
        url = json.loads(version['payload'])['url']
        method, evidence = 'isolated_act', {'unit_locator': unit, 'boundary_evidence': record['boundary_evidence']}
    elif (context['publisher']['kind'] == 'gazette' and record['record_type'] == 'publication'
          and context['definition']['config'].get('document', {}).get('isolated') is True
          and any(context['definition']['config']['document'].get(key) for key in ('html_class', 'html_tag'))):
        url, unit_key = record['url'], 'whole'
        if not any(link['url'] == url for link in record['observed_links']):
            raise ValueError('Gazette publication requires its observed record URL')
        resource = register_resource(repo, context['source_id'], url, connection=db)
        method, evidence = 'container', {'gazette_publication': True, 'record_locator': record['record_locator']}
    elif record.get('document_url') is not None:
        url, unit_key = record['document_url'], 'whole'
        field = record.get('field_evidence', {}).get('document_url')
        if not isinstance(field, dict) or not any(link['url'] == url for link in record['observed_links']):
            raise ValueError('Document relationship requires its literal mapped field and observed link')
        resource = register_resource(repo, context['source_id'], url, connection=db)
        method, evidence = 'container', {'record_locator': record['record_locator'], 'field': field}
    else:
        return []
    if not public_url(url):
        raise ValueError('Inventory target must be a public URL')
    grant = _retain_grant(db, context, workspace, resource, unit_key, method, evidence, url)
    _retain_inventory_item(db, workspace, record, resource, unit_key, url, grant)
    _schedule_owned_work(db, repo, context, workspace, resource, unit_key, grant, evidence, method, url)
    from .ingestion_annex_inventory import retain_annex_inventory
    return [grant] + retain_annex_inventory(db, repo, context, workspace)


def _retain_grant(db, context, workspace, resource, unit, method, evidence, url):
    key = identity({'workspace': workspace['id'], 'resource': resource, 'unit': unit,
                    'source': context['source_id'], 'record': context['record_key'], 'method': method})
    proof = {'registry_id': context['registry_id'], 'reader_revision': context['reader_revision'],
        'workspace_id': workspace['id'], 'record_revision': context['record_revision'], 'url': url,
        'record_key': context['record_key'], 'source_id': context['source_id'], 'evidence': evidence}
    inspected = evidence.get('inspection')
    if inspected is not None and 'publications' in inspected:
        proof['publications'] = inspected['publications']
    if context['publisher']['kind'] == 'organizer':
        proof['employer'] = workspace['identity_evidence']['employer']
    previous = db.execute('SELECT active FROM ingestion_resource_grants WHERE id=?', (key,)).fetchone()
    db.execute('''INSERT INTO ingestion_resource_grants VALUES (?,?,?,?,?,?,?,?,?,1,?)
        ON CONFLICT(id) DO UPDATE SET record_revision=excluded.record_revision,payload=excluded.payload,
        active=1,updated_at=excluded.updated_at''', (key, workspace['id'], resource, unit, context['source_id'],
            context['record_key'], context['record_revision'], method, encode(proof), int(time.time())))
    from .ingestion_proof_search import retain_proof_input
    retain_proof_input(db, 'grant', key, resource, {'workspace': workspace['id'], 'unit': unit, 'method': method, 'proof': proof},
        reactivated=previous is not None and not bool(previous['active']))
    from .ingestion_hierarchy_grants import retain_grant_dependencies
    retain_grant_dependencies(db, key, context)
    return key


def _retain_inventory_item(db, workspace, record, resource, unit, url, grant):
    kind, priority = _document_priority(record['title'])
    old = db.execute('SELECT metadata FROM workspace_documents WHERE workspace_id=? AND url=?', (workspace['id'], url)).fetchone()
    metadata = json.loads(old['metadata']) if old is not None else {'ingestion_version': 2, 'units': {}}
    previous = metadata['units'].get(unit)
    metadata['units'][unit] = {'resource_key': resource, 'unit_key': unit, 'grant_id': grant,
        'title': record['title'],
        'relationship_state': 'owned', 'published_at': record.get('published_at'), 'effective_at': None,
        'date_evidence': record.get('field_evidence', {}).get('published_at'), 'priority_reason': kind,
        'source_id': workspace['identity_evidence']['source_id']}
    db.execute('''INSERT INTO workspace_documents(workspace_id,url,kind,priority,metadata,updated_at) VALUES (?,?,?,?,?,?)
        ON CONFLICT(workspace_id,url) DO UPDATE SET kind=excluded.kind,priority=excluded.priority,
        metadata=excluded.metadata,updated_at=excluded.updated_at''',
        (workspace['id'], url, kind, priority, encode(metadata), int(time.time())))
    if previous is None or any(previous.get(field) != metadata['units'][unit][field] for field in ('published_at', 'date_evidence')):
        db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
            ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''',
            (workspace['id'],))


def _schedule_owned_work(db, repo, context, workspace, resource, unit, grant, evidence, method, url):
    if document_work_scope(db, workspace, url, unit) == 'none':
        return
    state = db.execute('SELECT semantic_generation FROM ingestion_resource_state WHERE resource_key=?', (resource,)).fetchone()
    if state is None:
        raise ValueError('Owned inventory has no public resource state')
    if state['semantic_generation'] == 0:
        request_fetch(repo, resource, context['source_id'], 1, connection=db)
        return
    # A second equivalent proof adds provenance, not another extraction generation.
    effective = {'ownership': method, 'institution': workspace['institution_id'], 'notice_id': workspace['notice_id'],
        'policy_revision': 1, 'permission': {'workspace_id': workspace['id'], 'resource_key': resource, 'unit_key': unit}}
    if method == 'isolated_act':
        effective['unit_locator'] = evidence['unit_locator']
    request_association(repo, workspace['id'], resource, unit, effective,
        {'grant_id': grant, 'source_id': context['source_id'], 'record_key': context['record_key']}, context['source_id'], connection=db)


def _document_priority(title):
    title = normalized(title)
    for pattern, kind, priority in ((r'homolog|suspens|cancel', 'lifecycle', 0),
            (r'retific|reabert|prorrog|cronograma', 'schedule', 1), (r'edital|autoriz', 'identity', 2),
            (r'prova|gabarito', 'historical_exam', 10)):
        if re.search(pattern, title):
            return kind, priority
    return 'supplementary', 5
