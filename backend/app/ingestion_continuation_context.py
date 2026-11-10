"""Pin a bounded predecessor page without admitting neighbouring acts from shared PDF bytes."""
import hashlib
import json

from .document_quality import POLICY_VERSION
from .page_validation_readers import required_policy
from .ingestion_validated_facts import validated_tokens,validated_pages
from .ingestion_units import isolated_act_pages


def continuation_expression(db, repo, association, document, page_alias='page', lock=False):
    """Build an indexed dependency token only for pages declaring a continuation."""
    if page_alias not in ('page', 'candidate'):
        raise ValueError('Invalid continuation query alias')
    if not hasattr(db, 'raw'):
        db.create_function('ingestion_sha256', 1, lambda text: hashlib.sha256(text.encode()).hexdigest(), deterministic=True)
    hashed = "encode(sha256(convert_to(prior.stage || ':' || prior.payload || ':' || prior.validation,'UTF8')),'hex')" if hasattr(db, 'raw') else "ingestion_sha256(prior.stage || ':' || prior.payload || ':' || prior.validation)"
    accepted = repo._json_field(db, 'prior.validation', 'accepted') + " IN ('1','true')"
    parameters = ['%continua%']
    owned = ''
    if association['unit_key'] != 'whole':
        unit = json.loads(association['desired_input'])['context'].get('unit_locator', {})
        stage = "'native'"
        if 'page_evidence' in unit:
            from .ingestion_units import _unit_locator, unit_stage_expression
            unit = _unit_locator({**json.loads(association['desired_input']), 'document': document})
            stage = unit_stage_expression(unit, 'prior')
        owned = ' AND prior.stage=' + stage + ''' AND EXISTS (SELECT 1 FROM ingestion_unit_page_refs owned
            WHERE owned.association_id=? AND owned.generation=? AND owned.page=prior.page)'''
        parameters.extend([association['id'], association['desired_generation']])
    lock_sql = ' FOR SHARE' if lock and hasattr(db, 'raw') else ''
    predecessor = "(SELECT " + hashed + ''' FROM document_page_versions prior WHERE prior.digest=''' + page_alias + '''.digest
        AND prior.policy_version=''' + page_alias + '''.policy_version AND prior.page=''' + page_alias + '''.page-1 AND ''' + accepted + owned + '''
        ORDER BY CASE prior.stage WHEN 'layout' THEN 0 WHEN 'native' THEN 1 WHEN 'ocr' THEN 2 ELSE 3 END LIMIT 1''' + lock_sql + ')'
    text = repo._json_field(db, page_alias + '.payload', 'text')
    current_hash = hashed.replace('prior.', page_alias + '.')
    return "CASE WHEN " + page_alias + ".stage='layout' OR lower(" + text + ") LIKE ? THEN " + current_hash + " || ':' || COALESCE(" + predecessor + ",'missing') ELSE 'none' END", parameters


def continuation_token(db, repo, association, document, page, stage):
    """Read one physical page dependency for commit and catalog fencing."""
    if stage == 'html':
        from .ingestion_html_facts import html_fact_ranges
        return next((unit['_continuation_context'] for unit in html_fact_ranges(db, association) if unit['page'] == page), None)
    if required_policy(db,document['sha256']) is not None:
        tokens=validated_tokens(db,repo,association,document,[page])
        selected=tokens.get(page)
        return selected[1] if selected is not None and selected[0]==stage else None
    expression, parameters = continuation_expression(db, repo, association, document, lock=True)
    suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
    accepted = repo._json_field(db, 'page.validation', 'accepted') + " IN ('1','true')"
    better = repo._json_field(db, 'better.validation', 'accepted') + " IN ('1','true')"
    order = "CASE {}.stage WHEN 'layout' THEN 0 WHEN 'native' THEN 1 WHEN 'ocr' THEN 2 ELSE 3 END"
    unit = json.loads(association['desired_input'])['context'].get('unit_locator', {}) if association['unit_key'] != 'whole' else {}
    mapped_unit = 'page_evidence' in unit
    better_guard = ''' AND NOT EXISTS (
        SELECT 1 FROM document_page_versions better WHERE better.digest=page.digest AND better.page=page.page
        AND better.policy_version=page.policy_version AND ''' + better + ' AND ' + order.format('better') + '<' + order.format('page') + ')' if not mapped_unit else ''
    owned_stage = ''
    if mapped_unit:
        from .ingestion_units import _unit_locator, unit_stage_expression
        locator = _unit_locator({**json.loads(association['desired_input']), 'document': document})
        owned_stage = ' AND page.stage=' + unit_stage_expression(locator, 'page')
    row = db.execute('SELECT ' + expression + ''' AS token FROM document_page_versions page
        WHERE page.digest=? AND page.policy_version=? AND page.page=? AND page.stage=? AND ''' + accepted + owned_stage + better_guard + suffix,
        (*parameters, document['sha256'], POLICY_VERSION, page, stage)).fetchone()
    return row['token'] if row is not None else None


def predecessor_page(db, repo, association, document, page):
    """Read at most one accepted physical predecessor inside this association's owned unit."""
    if required_policy(db,document['sha256']) is not None:
        current=validated_tokens(db,repo,association,document,[page['page']]).get(page['page'])
        if current is None or current != (page['_stage'],page['_continuation_context']):
            return None
        rows=[{'page':page['page'],'stage':page['_stage'],'token':page['_continuation_context']}]
        current=validated_pages(db,repo,association,document,rows)
        return current[0]['_predecessor'] if current else None
    if page['page'] == 1 or page['_continuation_context'] == 'none' or page['_continuation_context'].endswith(':missing'):
        return None
    accepted = repo._json_field(db, 'validation', 'accepted') + " IN ('1','true')"
    unit = ''
    if association['unit_key'] != 'whole':
        locator = json.loads(association['desired_input'])['context'].get('unit_locator', {})
        unit = " AND stage='native'"
        if 'page_evidence' in locator:
            from .ingestion_units import _unit_locator, unit_stage_expression
            locator = _unit_locator({**json.loads(association['desired_input']), 'document': document})
            unit = ' AND stage=' + unit_stage_expression(locator, 'page')
    row = db.execute('''SELECT stage,payload,validation FROM document_page_versions page
        WHERE digest=? AND policy_version=? AND page=? AND ''' + accepted + unit + '''
        ORDER BY CASE stage WHEN 'layout' THEN 0 WHEN 'native' THEN 1 WHEN 'ocr' THEN 2 ELSE 3 END LIMIT 1''',
        (document['sha256'], POLICY_VERSION, page['page'] - 1)).fetchone()
    if row is None:
        return None
    if association['unit_key'] != 'whole':
        owned = isolated_act_pages(db, association['id'], association['desired_generation'], document['sha256'], page['page'] - 1, 1)
        return owned[0] if owned and owned[0]['page'] == page['page'] - 1 else None
    return {**json.loads(row['payload']), 'validation': json.loads(row['validation'])}
