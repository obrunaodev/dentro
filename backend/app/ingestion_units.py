"""Reconcile isolated acts using bounded references into already validated shared gazette pages."""
import hashlib
import json

from .document_quality import POLICY_VERSION
from .ingestion_permissions import require_resource_permission
from .ingestion_resources import immutable_input
from .ingestion_storage import transaction
from .ingestion_work import begin_association, complete_association, continue_association, execution_context


def reconcile_isolated_act(repo, job):
    """Checkpoint at most eight owned page ranges without re-extracting an entire shared edition."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid isolated act job')
    with transaction(repo) as db:
        execution = begin_association(repo, job, connection=db)
        unit = _unit_locator(execution['input'])
        row = db.execute('''SELECT COUNT(*) AS pages,MAX(page) AS last_page FROM ingestion_unit_page_refs
            WHERE association_id=? AND generation=?''', (job['payload']['association_id'], execution['generation'])).fetchone()
        first = unit['start']['page'] if row['last_page'] is None else row['last_page'] + 1
        if row['pages'] != first - unit['start']['page']:
            raise ValueError('Isolated act checkpoint is not contiguous')
        end = min(unit['end']['page'], first + 7)
        digest = execution['input']['document']['sha256']
        pages = db.execute('''SELECT page,payload,validation FROM document_page_versions
            WHERE digest=? AND policy_version=? AND stage=? AND page>=? AND page<=? ORDER BY page''',
            (digest, POLICY_VERSION, unit.get('page_stage', 'native'), first, end)).fetchall()
        refs = _references(pages, unit, first, end)
        execution_context(db, job, execution['id'])
        if refs is None:
            return continue_association(repo, job, execution['id'], 'ingestion_reconcile',
                                        'unit_boundaries_require_revalidation', connection=db)
        for ref in refs:
            db.execute('INSERT INTO ingestion_unit_page_refs VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING',
                (job['payload']['association_id'], execution['generation'], ref['page'],
                 ref['first_line'], ref['last_line'], ref['text_sha256']))
        if end < unit['end']['page']:
            return continue_association(repo, job, execution['id'], 'ingestion_reconcile', connection=db)
        count = unit['end']['page'] - unit['start']['page'] + 1
        return complete_association(repo, job, execution['id'], {'digest': digest, 'unit_key': unit['unit_key'],
            'validation_policy': POLICY_VERSION, 'validation': {'stage': 'complete', 'total_pages': count,
                'accepted_pages': count, 'unresolved_pages': []}, 'page_range': [unit['start']['page'], unit['end']['page']]}, connection=db)


def _unit_locator(target):
    context = target['context']
    unit = context.get('unit_locator')
    if (context.get('ownership') != 'isolated_act' or target['document']['media_type'] != 'application/pdf'
            or not isinstance(unit, dict) or unit.get('raw_revision') != target['raw_revision']):
        raise ValueError('Unit requires its positively owned immutable gazette version')
    if unit.get('page_stage', 'native') not in ('native', 'layout'):
        raise ValueError('Unsupported isolated act page stage')
    for name in ('start', 'end'):
        point = unit.get(name)
        if (not isinstance(point, dict) or type(point.get('page')) is not int or point['page'] < 1
                or type(point.get('line')) is not int or point['line'] < 1
                or not isinstance(point.get('text_sha256'), str) or len(point['text_sha256']) != 64):
            raise ValueError('Invalid isolated act page/line boundary')
    if (unit['start']['page'], unit['start']['line']) > (unit['end']['page'], unit['end']['line']):
        raise ValueError('Isolated act boundaries are reversed')
    return unit


def _references(rows, unit, first, end):
    if [row['page'] for row in rows] != list(range(first, end + 1)):
        return None
    refs = []
    for row in rows:
        page, check = json.loads(row['payload']), json.loads(row['validation'])
        if (check.get('accepted') is not True or page.get('page') != row['page'] or not isinstance(page.get('text'), str)):
            return None
        text = page['text']
        digest = hashlib.sha256(text.encode()).hexdigest()
        lines = text.splitlines()
        starts, ends = row['page'] == unit['start']['page'], row['page'] == unit['end']['page']
        if starts and unit['start']['text_sha256'] != digest or ends and unit['end']['text_sha256'] != digest:
            return None
        begin, finish = unit['start']['line'] if starts else 1, unit['end']['line'] if ends else len(lines)
        if not 1 <= begin <= finish <= len(lines):
            return None
        refs.append({'page': row['page'], 'first_line': begin, 'last_line': finish, 'text_sha256': digest})
    return refs


def isolated_act_pages(db, association_id, generation, digest, first_page=1, limit=8):
    """Resolve only committed owned line ranges; never expose neighbouring acts sharing the page cache."""
    if (not isinstance(association_id, str) or type(generation) is not int or generation < 1 or not isinstance(digest, str)
            or type(first_page) is not int or first_page < 1 or type(limit) is not int or not 1 <= limit <= 8):
        raise ValueError('Invalid isolated act evidence request')
    if not hasattr(db, 'raw') and not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    association = db.execute('SELECT desired_generation,desired_input,resource_key,unit_key FROM contest_resources WHERE id=?',
                             (association_id,)).fetchone()
    if association is None or association['desired_generation'] != generation or association['unit_key'] == 'whole':
        raise ValueError('Act evidence belongs to another reconciliation generation')
    target = json.loads(association['desired_input'])
    require_resource_permission(db, target)
    if immutable_input(db, association['resource_key'], target['semantic_generation'])['document']['sha256'] != digest:
        raise ValueError('Act evidence digest belongs to another resource')
    rows = db.execute('''SELECT r.*,p.payload,p.validation FROM ingestion_unit_page_refs r JOIN document_page_versions p
        ON p.digest=? AND p.page=r.page AND p.stage=? AND p.policy_version=?
        WHERE r.association_id=? AND r.generation=? AND r.page>=? ORDER BY r.page LIMIT ?''',
        (digest, target['context']['unit_locator'].get('page_stage', 'native'), POLICY_VERSION, association_id, generation, first_page, limit)).fetchall()
    pages = []
    for row in rows:
        page = json.loads(row['payload'])
        if (json.loads(row['validation']).get('accepted') is not True or hashlib.sha256(page['text'].encode()).hexdigest() != row['text_sha256']):
            raise ValueError('Stored act locator requires requalification against changed page text')
        pages.append({'page': row['page'], 'text': '\n'.join(page['text'].splitlines()[row['first_line'] - 1:row['last_line']]),
                      'validation': {'accepted': True, 'scope': 'isolated_act'}, 'text_sha256': row['text_sha256'],
                      'first_line': row['first_line'], 'last_line': row['last_line']})
    return pages
