"""Read bounded, currently authorized text belonging to a single v2 workspace unit."""
import json

from .document_quality import POLICY_VERSION
from .page_validation_readers import required_policy, selected_pages, resolved_page
from .ingestion_permissions import require_resource_permission
from .ingestion_resources import immutable_input
from .ingestion_storage import identifier, identity, lock_workspace_plan, transaction, workspace_plan
from .ingestion_units import isolated_act_pages
from .ingestion_routes import RouteChanged


def owned_text_batch(repo, workspace_id, association_id, after=0, limit=8):
    """Read accepted pages for one owned unit; callers must separately verify the account's scope."""
    identifier(workspace_id)
    identifier(association_id)
    if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 8:
        raise ValueError('Invalid owned text page range')
    with transaction(repo) as db:
        row = db.execute('SELECT * FROM contest_resources WHERE id=?', (association_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown workspace resource')
        target = json.loads(row['desired_input'])
        permission = target.get('context', {}).get('permission', {})
        if (not isinstance(permission, dict) or permission.get('workspace_id') != row['workspace_id'] or permission.get('resource_key') != row['resource_key']
                or permission.get('unit_key') != row['unit_key']):
            raise ValueError('Owned text requires an exact qualified workspace resource')
        require_resource_permission(db, target)
        roots = lock_workspace_plan(db, workspace_plan(db, [workspace_id, row['workspace_id']]))
        if roots[workspace_id] != roots[row['workspace_id']]:
            raise ValueError('Resource does not belong to this workspace')
        current = db.execute('SELECT desired_generation,desired_input FROM contest_resources WHERE id=?'
                             + (' FOR SHARE' if hasattr(db, 'raw') else ''), (association_id,)).fetchone()
        if current['desired_generation'] != row['desired_generation'] or current['desired_input'] != row['desired_input']:
            raise ValueError('Workspace resource changed during text authorization')
        document = immutable_input(db, row['resource_key'], target['semantic_generation'])['document']
        complete = row['applied_generation'] == row['desired_generation'] and current_validation_complete(db,row,target,document)
        if row['unit_key'] != 'whole':
            pages = isolated_act_pages(db, association_id, row['desired_generation'], document['sha256'], after + 1, limit)
            end = target['context']['unit_locator']['end']['page']
            following = pages[-1]['page'] if pages and pages[-1]['page'] < end else None
        elif document['media_type'] == 'application/pdf':
            pages, following = _pdf_pages(db, document['sha256'], after, limit)
        elif document['media_type'] == 'text/html':
            pages, following = _html_page(db, row['resource_key'], target['semantic_generation'], complete, after)
        else:
            raise ValueError('Unsupported owned text media type')
    return {'url': document['url'], 'sha256': document['sha256'], 'unit_key': row['unit_key'],
            'generation': row['desired_generation'], 'document_complete': complete,
            'pages': pages, 'next_after': following}


def _pdf_pages(db, digest, after, limit):
    metadata = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                          (digest, POLICY_VERSION)).fetchone()
    if metadata is None:
        return [], None
    end = min(after + limit, metadata['total_pages'])
    policy=required_policy(db,digest)
    if policy is not None:
        decisions=selected_pages(db,digest,policy,after+1,max(0,end-after)) if after<end else {}
        pages=[resolved_page(decision) for decision in decisions.values() if decision['state']=='accepted']
        return pages,end if end<metadata['total_pages'] else None
    rows = db.execute('''SELECT page,stage,payload,validation FROM document_page_versions
        WHERE digest=? AND policy_version=? AND page>? AND page<=? ORDER BY page,
        CASE stage WHEN 'native' THEN 0 WHEN 'layout' THEN 1 WHEN 'ocr' THEN 2 ELSE 3 END''',
        (digest, POLICY_VERSION, after, end)).fetchall()
    pages = {}
    for row in rows:
        page, validation = json.loads(row['payload']), json.loads(row['validation'])
        if (row['page'] not in pages and validation.get('accepted') is True and page.get('page') == row['page']
                and isinstance(page.get('text'), str)):
            pages[row['page']] = {'page': row['page'], 'text': page['text'], 'validation': validation}
    return [pages[number] for number in sorted(pages)], end if end < metadata['total_pages'] else None


def _html_page(db, resource, generation, complete, after):
    if not complete or after:
        return [], None
    row = db.execute('SELECT payload FROM resource_semantics WHERE resource_key=? AND generation=?', (resource, generation)).fetchone()
    projection = json.loads(row['payload'])
    from .ingestion_html import current_html_projection
    if not current_html_projection(projection):
        raise RouteChanged('Owned HTML decoding requires requalification')
    if projection.get('kind') != 'declared_html_body' or not isinstance(projection.get('text'), str):
        raise ValueError('Owned HTML has no validated content boundary')
    return [{'page': None, 'text': projection['text'], 'validation': {'accepted': True, 'scope': 'declared_html_body'}}], None


def workspace_chat_documents(repo, workspace_id):
    """Build a bounded assistant context after the caller has checked the account's workspace scope."""
    identifier(workspace_id)
    with repo.connection() as db:
        inspections = db.execute('''SELECT link.source_id,link.record_key,link.revision FROM workspace_record_links link
            JOIN ingestion_inspection_evidence evidence ON evidence.source_id=link.source_id
            AND evidence.record_key=link.record_key AND evidence.record_revision=link.revision AND evidence.state='verified'
            WHERE link.workspace_id=? ORDER BY link.source_id,link.record_key LIMIT 17''', (workspace_id,)).fetchall()
    documents, partial, remaining_pages, remaining_chars = [], len(inspections) > 16, 64, 500000
    for row in inspections[:16]:
        if remaining_chars <= 0:
            partial = True
            break
        try:
            item = _inspection_document(repo, workspace_id, row)
            text = item['pages'][0]['text'][:remaining_chars]
            truncated = len(text) < len(item['pages'][0]['text'])
            partial |= truncated
            item['pages'][0]['text'] = text
            if truncated:
                item['status'] = 'extracted_partial'
            documents.append(item)
            remaining_chars -= len(text)
            remaining_pages -= 1
        except (RouteChanged, ValueError, OSError):
            partial = True
    available = 16 - len(documents)
    with repo.connection() as db:
        rows = db.execute('SELECT id FROM contest_resources WHERE workspace_id=? ORDER BY id LIMIT ?',
                          (workspace_id, available + 1)).fetchall()
    partial |= len(rows) > available
    for row in rows[:available]:
        pages, cursor, document, document_partial = [], 0, None, False
        try:
            while remaining_pages > 0 and remaining_chars > 0:
                batch = owned_text_batch(repo, workspace_id, row['id'], after=cursor, limit=min(8, remaining_pages))
                for page in batch['pages']:
                    if remaining_chars <= 0:
                        document_partial = True
                        break
                    text = page['text'][:remaining_chars]
                    document_partial |= len(text) < len(page['text'])
                    pages.append({**page, 'text': text})
                    remaining_chars -= len(text)
                remaining_pages -= max(1, len(batch['pages']))
                document = batch
                document_partial |= not batch['document_complete']
                if batch['next_after'] is None:
                    break
                cursor = batch['next_after']
            if document is None:
                partial = True
                break
            document_partial |= document['next_after'] is not None
            partial |= document_partial
            documents.append({'id': 'workspace-' + row['id'], **_document_metadata(repo, workspace_id, document),
                'url': document['url'], 'sha256': document['sha256'], 'unit_key':document['unit_key'],
                'generation':document['generation'], 'pages': pages,
                'status': 'extracted_partial' if document_partial else 'extracted'})
        except (RouteChanged, ValueError, OSError):
            partial = True
    documents.sort(key=lambda document: (document['published_at'] is None, document['published_at'] or '', document['id']))
    return {'documents': documents, 'partial': partial}


def _document_metadata(repo, workspace, document):
    with repo.connection() as db:
        row = db.execute('SELECT kind,metadata FROM workspace_documents WHERE workspace_id=? AND url=?', (workspace, document['url'])).fetchone()
    unit = json.loads(row['metadata']).get('units', {}).get(document['unit_key'], {}) if row is not None else {}
    return {'title': unit.get('title', 'Documento oficial'), 'published_at': unit.get('published_at'),
            'kind': row['kind'] if row is not None else 'publication'}


def verify_workspace_evidence(repo, workspace):
    """Revalidate the official identity record before disclosing a preliminary workspace."""
    from .ingestion_record_context import evidence_context, require_record_context
    from .ingestion_organizers import require_organizer_record
    if not isinstance(workspace, dict) or not isinstance(workspace.get('identity_evidence'), dict):
        raise ValueError('Workspace has no official identity evidence')
    proof = workspace['identity_evidence']
    context = evidence_context(repo, proof.get('source_id'), proof.get('record_key'), proof.get('record_revision'))
    with transaction(repo) as db:
        require_record_context(db, context)
        require_organizer_record(db, context)
        _require_native_workspace(db, context, workspace['id'], 'lead_pdf' in proof)
        link = db.execute('''SELECT 1 FROM workspace_record_links WHERE workspace_id=? AND source_id=?
            AND record_key=? AND revision=?''', (workspace['id'], context['source_id'], context['record_key'], context['record_revision'])).fetchone()
        if link is None:
            raise RouteChanged('Workspace identity evidence no longer belongs to this concurso')


def workspace_documents_current(repo, workspace_id, original):
    """Keep an answer only if its cited authorized pages remain present and unchanged."""
    current = {document['id']: document for document in workspace_chat_documents(repo, workspace_id)['documents']}
    for document in original:
        latest = current.get(document['id'])
        if (latest is None or latest['sha256'] != document['sha256'] or latest['url'] != document['url']
                or latest.get('validation_dependencies')!=document.get('validation_dependencies')):
            return False
        if latest.get('unit_key')!=document.get('unit_key') or latest.get('generation')!=document.get('generation'):
            return False
        pages = {_page_identity(page) for page in latest['pages']}
        if any(_page_identity(page) not in pages for page in document['pages']):
            return False
    return True


def _inspection_document(repo, workspace_id, row):
    from .ingestion_record_context import evidence_context, require_record_context
    from .ingestion_organizers import require_organizer_record
    context = evidence_context(repo, row['source_id'], row['record_key'], row['revision'])
    inspection = context.get('inspection')
    from .ingestion_encoding_context import current_inspection
    if not current_inspection(inspection):
        raise RouteChanged('Inspected record decoding requires requalification')
    with transaction(repo) as db:
        require_record_context(db, context)
        require_organizer_record(db, context)
        _require_native_workspace(db, context, workspace_id)
        link = db.execute('''SELECT 1 FROM workspace_record_links WHERE workspace_id=? AND source_id=?
            AND record_key=? AND revision=?''', (workspace_id, row['source_id'], row['record_key'], row['revision'])).fetchone()
        if link is None:
            raise RouteChanged('Inspected record no longer belongs to this workspace')
        validation_dependencies=_inspection_validation(db,inspection)
    key = identity({'source': row['source_id'], 'record': row['record_key'], 'revision': row['revision']})
    return {'id': 'inspection-' + key, 'title': context['record']['title'], 'url': inspection['url'],
            'published_at': context['record'].get('published_at'), 'kind': 'publication',
            'sha256': inspection['sha256'], 'status': 'extracted', 'validation_dependencies':validation_dependencies,
            'pages': [{'page': None, 'text': inspection['text']}]}


def _require_native_workspace(db, context, workspace_id, required=False):
    inspection = context.get('inspection')
    if not required and (inspection is None or 'lead_pdf' not in inspection):
        return
    from .ingestion_lead_proof import verified_lead
    from .ingestion_authority import require_authority
    publisher = require_authority(db, context['registry_id'])
    plan = workspace_plan(db, [workspace_id])
    canonical = plan['roots'][workspace_id]
    row = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (canonical,)).fetchone()
    if row is None:
        raise RouteChanged('Native preview has no current canonical workspace')
    checked = {**context, 'publisher': publisher}
    proof = verified_lead(db, checked, json.loads(row['payload']))
    resource = _current_native_resource(db, proof)
    require_resource_permission(db, {'context': {'ownership': 'container', 'permission': {
        'workspace_id': canonical, 'resource_key': resource, 'unit_key': 'whole'}}})
    # Permission may lock an independent record and canonical workspace. Resolve
    # it before locking the legal issuer; acquire no workspace locks afterward.
    if hasattr(db, 'raw') and publisher.get('institution_id') is not None:
        db.execute('SELECT payload FROM ingestion_organizations WHERE id=? FOR SHARE', (publisher['institution_id'],)).fetchone()
    current = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (canonical,)).fetchone()
    if current is None or current['payload'] != row['payload'] or workspace_plan(db, [workspace_id]) != plan:
        raise RouteChanged('Native preview workspace changed during authorization')
    # Stored verified state and another grant cannot lend current authority to
    # this preview's old operative issuer or old same-URL bytes.
    verified_lead(db, checked, json.loads(current['payload']))
    _current_native_resource(db, proof)


def _current_native_resource(db, proof):
    from .linked_resources import normalized_resource_url
    row = db.execute('''SELECT resource.resource_key,version.digest FROM linked_resources resource
        JOIN ingestion_resource_state state ON state.resource_key=resource.resource_key
        JOIN resource_versions version ON version.resource_key=state.resource_key AND version.revision=state.raw_revision
        WHERE resource.url=?''', (normalized_resource_url(proof['document']['url']),)).fetchone()
    if row is None or row['digest'] != proof['document']['sha256']:
        raise RouteChanged('Native preview no longer matches the current resource bytes')
    return row['resource_key']


def _page_identity(page):
    validation=page.get('validation',{})
    return (page['page'],page['text'],*(validation.get(key) for key in ('candidate_id','decision_id','policy_id')))


def current_validation_complete(db, association, target, document):
    """Keep saved extraction completion subordinate to the current validation selection."""
    if document['media_type']!='application/pdf':
        return True
    policy=required_policy(db,document['sha256'])
    if policy is None:
        return True
    if association['unit_key']=='whole':
        from .ingestion_page_plan import page_plan
        return page_plan(db,document['sha256'])['stage']=='complete'
    unit=target['context']['unit_locator']
    from .ingestion_gazette_validation import require_act_pages
    require_act_pages(db,document['sha256'],unit.get('page_evidence',{}))
    count=db.execute("""SELECT COUNT(*) FROM ingestion_unit_validation_refs ref
        JOIN page_validation_selections current ON current.document_sha256=ref.document_sha256
        AND current.page=ref.page AND current.policy_id=ref.policy_id
        AND current.candidate_id=ref.candidate_id AND current.decision_id=ref.decision_id
        JOIN page_validation_decisions decision ON decision.id=current.decision_id AND decision.outcome='accepted'
        WHERE ref.association_id=? AND ref.generation=? AND ref.policy_id=?""",
        (association['id'],association['desired_generation'],policy)).fetchone()[0]
    return count==unit['end']['page']-unit['start']['page']+1


def _inspection_validation(db, inspection):
    proof=inspection.get('lead_pdf')
    if proof is None:
        return None
    policy=required_policy(db,proof['document']['sha256'])
    if policy is None:
        return None
    # verified_lead already bounded and authenticated this supervised packet stream.
    count=len(proof['native']['output'].splitlines())-1
    decisions=selected_pages(db,proof['document']['sha256'],policy,1,count)
    return [{'page':number,**{key:value[key] for key in ('candidate_id','decision_id','policy_id')}}
            for number,value in decisions.items()]
