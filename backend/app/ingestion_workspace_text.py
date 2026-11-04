"""Read bounded, currently authorized text belonging to a single v2 workspace unit."""
import json

from .document_quality import POLICY_VERSION
from .ingestion_permissions import require_resource_permission
from .ingestion_resources import immutable_input
from .ingestion_storage import identifier, lock_workspace_plan, transaction, workspace_plan
from .ingestion_units import isolated_act_pages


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
        complete = row['applied_generation'] == row['desired_generation']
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
    if projection.get('kind') != 'declared_html_body' or not isinstance(projection.get('text'), str):
        raise ValueError('Owned HTML has no validated content boundary')
    return [{'page': None, 'text': projection['text'], 'validation': {'accepted': True, 'scope': 'declared_html_body'}}], None
