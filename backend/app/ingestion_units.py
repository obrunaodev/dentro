"""Reconcile isolated acts using bounded references into already validated shared gazette pages."""
import hashlib
import json

from .document_quality import POLICY_VERSION
from .page_validation_readers import required_policy, selected_pages, resolved_page
from .ingestion_unit_validation import unit_validation_rows, validation_refs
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
        validation_policy = required_policy(db,digest)
        if validation_policy is not None:
            stale=db.execute('''SELECT 1 FROM ingestion_unit_page_refs r LEFT JOIN ingestion_unit_validation_refs v
                ON v.association_id=r.association_id AND v.generation=r.generation AND v.page=r.page
                LEFT JOIN page_validation_selections current ON current.document_sha256=? AND current.page=r.page
                AND current.policy_id=? WHERE r.association_id=? AND r.generation=? AND
                (v.decision_id IS NULL OR v.policy_id<>? OR current.decision_id IS NULL OR current.decision_id<>v.decision_id) LIMIT 1''',
                (digest,validation_policy,job['payload']['association_id'],execution['generation'],validation_policy)).fetchone()
            if stale is not None:
                raise ValueError('Stored act validation requires requalification')
        pages = db.execute('''SELECT page,stage,payload,validation FROM document_page_versions page
            WHERE digest=? AND policy_version=? AND stage=''' + unit_stage_expression(unit, 'page') + '''
            AND page>=? AND page<=? ORDER BY page''', (digest, POLICY_VERSION, first, end)).fetchall()
        if validation_policy is not None:
            decisions=selected_pages(db,digest,validation_policy,first,end-first+1) if first <= end else {}
            pages=[]
            for number,decision in decisions.items():
                if decision['state'] != 'accepted':
                    continue
                page=resolved_page(decision)
                expected=unit.get('page_evidence',{}).get(str(number))
                expected_stage=expected['stage'] if expected is not None else unit.get('page_stage','native')
                if expected is not None and 'decision_id' in expected and any(expected.get(key)!=decision[key] for key in ('candidate_id','decision_id','policy_id')):
                    continue
                if decision['stage'] != expected_stage:
                    continue
                pages.append({'page':number,'stage':decision['stage'],'payload':json.dumps(page),
                    'validation':json.dumps(page['validation']),'decision':decision})
        refs = _references(pages, unit, first, end)
        execution_context(db, job, execution['id'])
        if refs is None:
            return continue_association(repo, job, execution['id'], 'ingestion_reconcile',
                                        'unit_boundaries_require_revalidation', connection=db)
        for ref in refs:
            db.execute('INSERT INTO ingestion_unit_page_refs VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING',
                (job['payload']['association_id'], execution['generation'], ref['page'],
                 ref['first_line'], ref['last_line'], ref['text_sha256']))
            if 'decision' in ref:
                decision=ref['decision']
                db.execute('INSERT INTO ingestion_unit_validation_refs VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
                    (job['payload']['association_id'],execution['generation'],ref['page'],digest,decision['policy_id'],
                     decision['candidate_id'],decision['decision_id'],decision['selection_generation']))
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
    if unit.get('page_stage', 'native') not in ('native', 'layout', 'ocr', 'vision'):
        raise ValueError('Unsupported isolated act page stage')
    for name in ('start', 'end'):
        point = unit.get(name)
        if (not isinstance(point, dict) or type(point.get('page')) is not int or point['page'] < 1
                or type(point.get('line')) is not int or point['line'] < 1
                or not isinstance(point.get('text_sha256'), str) or len(point['text_sha256']) != 64):
            raise ValueError('Invalid isolated act page/line boundary')
    if (unit['start']['page'], unit['start']['line']) > (unit['end']['page'], unit['end']['line']):
        raise ValueError('Isolated act boundaries are reversed')
    if 'page_evidence' in unit:
        pages = unit['page_evidence']
        first, last = unit['start']['page'], unit['end']['page']
        if (not isinstance(pages, dict) or len(pages) != last - first + 1 or len(pages) > 10000
                or any(str(number) not in pages for number in range(first, last + 1))):
            raise ValueError('Isolated act requires evidence for each physical page')
        for page in pages.values():
            if (not isinstance(page, dict) or page.get('stage') not in ('native', 'layout', 'ocr', 'vision')
                    or not isinstance(page.get('text_sha256'), str) or len(page['text_sha256']) != 64):
                raise ValueError('Invalid isolated act page evidence')
    return unit


def unit_stage_expression(unit, alias):
    """Select the evidenced extraction stage without interpolating unvalidated values."""
    if alias not in ('page', 'prior', 'p'):
        raise ValueError('Invalid unit page alias')
    pages = unit.get('page_evidence')
    if pages is None:
        stage = unit.get('page_stage', 'native')
        if stage not in ('native', 'layout', 'ocr', 'vision'):
            raise ValueError('Invalid unit page stage')
        return "'" + stage + "'"
    cases = []
    for key, value in pages.items():
        if (not isinstance(key, str) or not key.isdecimal() or str(int(key)) != key
                or not isinstance(value, dict) or value.get('stage') not in ('native', 'layout', 'ocr', 'vision')):
            raise ValueError('Invalid unit page stage mapping')
        cases.append('WHEN ' + key + " THEN '" + value['stage'] + "'")
    return '(CASE ' + alias + '.page ' + ' '.join(cases) + ' ELSE NULL END)'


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
        expected = unit.get('page_evidence', {}).get(str(row['page']))
        if expected is not None and (expected['stage'] != row['stage'] or expected['text_sha256'] != digest):
            return None
        lines = text.splitlines()
        starts, ends = row['page'] == unit['start']['page'], row['page'] == unit['end']['page']
        if starts and unit['start']['text_sha256'] != digest or ends and unit['end']['text_sha256'] != digest:
            return None
        begin, finish = unit['start']['line'] if starts else 1, unit['end']['line'] if ends else len(lines)
        if not 1 <= begin <= finish <= len(lines):
            return None
        ref={'page': row['page'], 'first_line': begin, 'last_line': finish, 'text_sha256': digest}
        if isinstance(row,dict) and 'decision' in row:
            ref['decision']=row['decision']
        refs.append(ref)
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
    pinned = immutable_input(db, association['resource_key'], target['semantic_generation'])
    if pinned['document']['sha256'] != digest:
        raise ValueError('Act evidence digest belongs to another resource')
    unit = _unit_locator({**target, 'document': pinned['document']})
    validation_policy=required_policy(db,digest)
    if validation_policy is not None:
        first=max(first_page,unit['start']['page'])
        numbers=list(range(first,min(first+limit,unit['end']['page']+1)))
        if not numbers:
            return []
        rows=validation_refs(db,association_id,generation,numbers)
        decisions=selected_pages(db,digest,validation_policy,first,len(numbers))
        return unit_validation_rows(association_id,generation,digest,rows,decisions)
    rows = db.execute('''SELECT r.*,p.payload,p.validation FROM ingestion_unit_page_refs r JOIN document_page_versions p
        ON p.digest=? AND p.page=r.page AND p.stage=''' + unit_stage_expression(unit, 'p') + ''' AND p.policy_version=?
        WHERE r.association_id=? AND r.generation=? AND r.page>=? ORDER BY r.page LIMIT ?''',
        (digest, POLICY_VERSION, association_id, generation, first_page, limit)).fetchall()
    pages = []
    for row in rows:
        page = json.loads(row['payload'])
        if (json.loads(row['validation']).get('accepted') is not True or hashlib.sha256(page['text'].encode()).hexdigest() != row['text_sha256']):
            raise ValueError('Stored act locator requires requalification against changed page text')
        pages.append({'page': row['page'], 'text': '\n'.join(page['text'].splitlines()[row['first_line'] - 1:row['last_line']]),
                      'validation': {'accepted': True, 'scope': 'isolated_act'}, 'text_sha256': row['text_sha256'],
                      'first_line': row['first_line'], 'last_line': row['last_line']})
    return pages
