"""Convert accepted owned pages into small cited facts without repeating document extraction."""
import json
import hashlib
import time
from collectors.banks import normalized

from .document_quality import POLICY_VERSION
from .page_validation_readers import required_policy
from .ingestion_validated_facts import pending_validated_pages, validated_tokens
from .ingestion_events import extract_official_events, extract_html_events
from .ingestion_continuation_context import continuation_expression, continuation_token, predecessor_page
from .evidence_text import opening_document
from .ingestion_employment_facts import extract_employment_frameworks
from .ingestion_fact_policy import fact_policy, fact_policy_is_current
from .ingestion_fact_context import fact_context
from .ingestion_permissions import require_resource_permission
from .ingestion_resources import immutable_input
from .ingestion_role_facts import extract_role_facts
from .ingestion_role_tables import vacancy_rows
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import encode, identifier, transaction
from .ingestion_units import isolated_act_pages
from .ingestion_work import lock_association
from .job_queue import Acknowledged, JobQueue, verify_lease


def request_page_facts(db, repo, association):
    """Handoff current qualified page evidence in the extraction checkpoint transaction."""
    target = json.loads(association['desired_input'])
    permission = target.get('context', {}).get('permission')
    if permission != {'workspace_id': association['workspace_id'], 'resource_key': association['resource_key'], 'unit_key': association['unit_key']}:
        return
    payload = {'association_id': association['id'], 'source_id': target['source_id'], '_ingestion_fence': target['_ingestion_fence']}
    JobQueue(repo).enqueue('ingestion_facts', 'association_facts:' + association['id'], payload, transaction=db)


def extract_page_facts(repo, job):
    """Parse no more than eight accepted pages and retain one continuation for later evidence."""
    association_id = identifier(job['payload'].get('association_id'))
    policy = fact_policy(repo)
    with transaction(repo) as db:
        association, target = _context(db, job, association_id)
        document = immutable_input(db, association['resource_key'], target['semantic_generation'])['document']
        document = {**document, 'owned_first_page': target['context']['unit_locator']['start']['page']
                    if association['unit_key'] != 'whole' else 1}
        context = fact_context(db, dict(association), target)
        pages = _pending_pages(db, repo, association, document, policy['version'], context['fingerprint'])
        if association['unit_key'] != 'whole' and required_policy(db,document['sha256']) is None:
            pages = _owned_act_pages(db, association, document, pages)
        for page in pages:
            if '_predecessor' not in page:
                page['_predecessor'] = None if page['_stage'] == 'html' else predecessor_page(db, repo, association, document, page)
        published = context['published_at']
        job['payload'] = {**job['payload'], 'fact_policy': policy['version'], 'fact_context': context['fingerprint'],
                          'fact_dependencies': _fact_dependencies(pages)}
        db.execute('UPDATE worker_jobs SET payload=? WHERE id=?', (encode(job['payload']), job['id']))
    facts = [_page_facts(document, page, policy['reference'], policy['states'], published, association['unit_key'],
                         policy['municipalities']) for page in pages]
    return _commit_page_facts(repo, job, association, document, policy, context, pages, facts)


def _commit_page_facts(repo, job, association, document, policy, context, pages, facts):
    with transaction(repo) as db:
        current, _ = _context(db, job, association['id'])
        latest = fact_context(db, dict(current), json.loads(current['desired_input']))
        tokens=validated_tokens(db,repo,current,document,[page['page'] for page in pages]) if pages and document['media_type']=='application/pdf' else None
        dependencies_changed = any((tokens.get(page['page']) != (page['_stage'],page['_continuation_context'])) for page in pages) if tokens is not None else any(continuation_token(db, repo, current, document, page['page'], page['_stage'])
                                   != page['_continuation_context'] for page in pages)
        if (dependencies_changed or latest != context or current['desired_generation'] != association['desired_generation'] or current['desired_input'] != association['desired_input']
                or not fact_policy_is_current(db, policy['fingerprint'])):
            return _acknowledge(db, job, current, True, policy['version'])
        for page, result in zip(pages, facts, strict=True):
            result.update(fact_context=context, continuation_context=page['_continuation_context'])
            if 'decision_id' in page.get('validation',{}):
                result['page_validation']={key:page['validation'][key] for key in ('candidate_id','decision_id','policy_id')}
            db.execute('''INSERT INTO ingestion_page_facts VALUES (?,?,?,?,?,?) ON CONFLICT(association_id,generation,page,stage,policy_version)
                DO UPDATE SET payload=excluded.payload''',
                (association['id'], association['desired_generation'], page['page'], page['_stage'], policy['version'], encode(result)))
        from .ingestion_semantic_layout import request_vacancy_layout
        request_vacancy_layout(db, repo, current, document, pages, facts)
        db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
            ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1''', (current['workspace_id'],))
        pending = _pending_pages(db, repo, current, document, policy['version'], context['fingerprint'])
        if pending:
            job['payload']['fact_dependencies'] = _fact_dependencies(pending)
        return _acknowledge(db, job, current, pending, policy['version'])


def _context(db, job, association_id):
    guard_routes(db, job['kind'], job['payload'])
    row = db.execute('SELECT * FROM contest_resources WHERE id=?', (association_id,)).fetchone()
    if row is None:
        raise ValueError('Missing fact association')
    target = json.loads(row['desired_input'])
    # A fresh worker may read retained pages after a deliberate owner change.
    # Its own fence governs writes; the old extraction fence is provenance only.
    if target['source_id'] != job['payload']['source_id']:
        raise RouteChanged('Fact association belongs to another source')
    permission = target.get('context', {}).get('permission')
    if permission != {'workspace_id': row['workspace_id'], 'resource_key': row['resource_key'], 'unit_key': row['unit_key']}:
        raise ValueError('Page facts require qualified owned evidence')
    require_resource_permission(db, target)
    current = lock_association(db, association_id)
    if current['desired_input'] != row['desired_input']:
        raise RouteChanged('Fact association changed during authorization')
    verify_lease(db, job)
    return current, target


def _pending_pages(db, repo, association, document, policy_version, context_key):
    if document['media_type'] == 'text/html':
        from .ingestion_html_facts import pending_html_facts
        return pending_html_facts(db, repo, association, policy_version, context_key)
    if document['media_type'] != 'application/pdf':
        return []
    if required_policy(db,document['sha256']) is not None:
        return pending_validated_pages(db,repo,association,document,policy_version,context_key)
    accepted = repo._json_field(db, 'page.validation', 'accepted') + " IN ('1','true')"
    better = repo._json_field(db, 'better.validation', 'accepted') + " IN ('1','true')"
    order = "CASE {}.stage WHEN 'layout' THEN 0 WHEN 'native' THEN 1 WHEN 'ocr' THEN 2 ELSE 3 END"
    unit = ''
    if association['unit_key'] != 'whole':
        target = json.loads(association['desired_input'])
        locator = target['context']['unit_locator']
        if 'page_evidence' in locator:
            from .ingestion_units import _unit_locator, unit_stage_expression
            stage = unit_stage_expression(_unit_locator({**target, 'document': document}), 'page')
        else:
            from .ingestion_units import unit_stage_expression
            stage = unit_stage_expression(locator, 'page')
        unit = ' AND page.stage=' + stage + ''' AND EXISTS (
            SELECT 1 FROM ingestion_unit_page_refs ref WHERE ref.association_id=? AND ref.generation=? AND ref.page=page.page)'''
    parameters = (association['id'], association['desired_generation'], policy_version, context_key, document['sha256'], POLICY_VERSION)
    if unit:
        parameters += (association['id'], association['desired_generation'])
    continuation, continuation_parameters = continuation_expression(db, repo, association, document)
    parameters = (*continuation_parameters, *parameters[:4], *continuation_parameters, *parameters[4:])
    rows = db.execute('''SELECT page.page,page.stage,page.payload,page.validation,''' + continuation + ''' AS continuation_context FROM document_page_versions page
        LEFT JOIN ingestion_page_facts fact ON fact.association_id=? AND fact.generation=? AND fact.page=page.page
        AND fact.stage=page.stage AND fact.policy_version=? AND ''' + repo._json_field(db, 'fact.payload', 'fact_context', 'fingerprint') + '''=? AND ''' + repo._json_field(db, 'fact.payload', 'continuation_context') + '=' + continuation + '''
        WHERE page.digest=? AND page.policy_version=? AND fact.page IS NULL AND ''' + accepted + unit + ''' AND NOT EXISTS (
        SELECT 1 FROM document_page_versions better WHERE better.digest=page.digest AND better.page=page.page
        AND better.policy_version=page.policy_version AND ''' + better + ' AND ' + (order.format('better') + '<' + order.format('page') if not unit else '1=0')
        + ') ORDER BY page.page LIMIT 8', parameters).fetchall()
    return [{**json.loads(row['payload']), 'validation': json.loads(row['validation']), '_stage': row['stage'], '_continuation_context': row['continuation_context']} for row in rows]


def _owned_act_pages(db, association, document, pages):
    result = []
    for page in pages:
        owned = isolated_act_pages(db, association['id'], association['desired_generation'], document['sha256'], page['page'], 1)
        if len(owned) != 1 or owned[0]['page'] != page['page']:
            raise RouteChanged('Owned act page changed before fact extraction')
        result.append({**owned[0], '_stage': page['_stage'], '_continuation_context': page['_continuation_context']})
    return result


def _page_facts(document, page, reference, states, published, unit, municipalities=()):
    if page['_stage'] == 'html':
        events = extract_html_events({**document, 'unit_key': unit}, page['text'], page['_html_locator'],
                                     published, page['_html_limited_scope'], page['_html_foreign_act'])
        return {'digest': document['sha256'], 'unit_key': unit, 'roles': [], 'events': events,
                'table_issues': [], 'allocation_tables': [], 'opening_notice': False, 'employment_frameworks': [], 'content_kind': 'html'}
    owned = {**document, 'pages': [page], 'unit_key': unit}
    inventory = extract_role_facts(owned, reference, states, municipalities, previous_page=page.get('_predecessor'), include_unconfirmed=True)
    roles = [role for role in inventory if role['is_it'] is True]
    events = extract_official_events(owned, roles, published_at=published)
    frameworks = extract_employment_frameworks(owned)
    if unit != 'whole':
        location = {'text_sha256': page['text_sha256'], 'unit_text_sha256': hashlib.sha256(page['text'].encode()).hexdigest(),
                    'first_line': page['first_line'], 'last_line': page['last_line']}
        for role in inventory:
            role['evidence'] = {field: [{**proof, **location} for proof in proofs] for field, proofs in role['evidence'].items()}
        for event in events:
            event['evidence'] = [{**proof, **location} for proof in event['evidence']]
        for framework in frameworks:
            framework['evidence'] = [{**proof, **location} for proof in framework['evidence']]
    _, table_issues = vacancy_rows(page)
    allocation_tables = []
    previous = page.get('_predecessor')
    if (unit == 'whole' and page['_stage'] == 'layout' and isinstance(previous, dict)
            and isinstance(previous.get('layout'), dict) and isinstance(page.get('layout'), dict)):
        from .ingestion_allocation_tables import continued_immediate_vacancies
        table = continued_immediate_vacancies(previous, page)
        if table is not None:
            allocation_tables.append({**table, 'source_url': document['url'], 'document_sha256': document['sha256']})
    if 'decision_id' in page.get('validation',{}):
        citations={value['page']:value['validation'] for value in [page,*([previous] if previous else [])]}
        for proofs in [*(items for role in inventory for items in role['evidence'].values()),
                       *(event['evidence'] for event in events),*(framework['evidence'] for framework in frameworks),
                       *([table['header'],table['table']] for table in allocation_tables)]:
            for proof in proofs:
                validation=citations.get(proof.get('page'))
                if validation is not None:
                    proof.update({key:validation[key] for key in ('candidate_id','decision_id','policy_id')})
    scope_roles = [{'id': role['id'], 'title': role['title'], 'evidence': role['evidence']['title']} for role in inventory]
    return {'digest': document['sha256'], 'unit_key': unit, 'roles': roles, 'scope_roles': scope_roles, 'events': events, 'table_issues': table_issues, 'allocation_tables': allocation_tables,
        'opening_notice': page['page'] == document.get('owned_first_page', 1) and opening_document(owned, normalized),
        'employment_frameworks': frameworks}


def _fact_dependencies(pages):
    return [{'page': page['page'], 'stage': page['_stage'], 'token': page['_continuation_context']}
            for page in pages if page['_continuation_context'] != 'none']


def _acknowledge(db, job, current, pending, policy_version):
    target = json.loads(current['desired_input'])
    payload = {'association_id': current['id'], 'source_id': target['source_id'],
               '_ingestion_fence': job['payload']['_ingestion_fence'], 'fact_policy': policy_version,
               'fact_context': job['payload']['fact_context'],
               'fact_dependencies': job['payload'].get('fact_dependencies', [])}
    verify_lease(db, job)
    db.execute('''UPDATE worker_jobs SET state=?,payload=?,attempts=0,available_at=?,updated_at=?,
        lease_token=NULL,lease_until=NULL WHERE id=?''',
        ('queued' if pending else 'succeeded', encode(payload), int(time.time()), int(time.time()), job['id']))
    return Acknowledged('facts_continued' if pending else 'facts_complete')
