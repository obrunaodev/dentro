"""Resolve decision-bound page facts and predecessor dependencies in bounded batches."""
from .page_validation_readers import required_policy, resolved_page
from .page_validation_store import resolve_page_set
from .ingestion_routes import RouteChanged
from .ingestion_unit_validation import validation_refs, unit_validation_rows


def _query(repo,db,association,document,policy):
    owned=association['unit_key'] != 'whole'
    previous_guard=current_guard=''
    prefix=[]
    suffix=[]
    if owned:
        previous_guard=''' AND EXISTS (SELECT 1 FROM ingestion_unit_validation_refs owned
            WHERE owned.association_id=? AND owned.generation=? AND owned.page=prior.page
            AND owned.policy_id=prior.policy_id AND owned.candidate_id=prior.candidate_id AND owned.decision_id=prior.decision_id)'''
        current_guard=''' AND EXISTS (SELECT 1 FROM ingestion_unit_validation_refs owned
            WHERE owned.association_id=? AND owned.generation=? AND owned.page=page.page
            AND owned.policy_id=page.policy_id AND owned.candidate_id=page.candidate_id AND owned.decision_id=page.decision_id)'''
        prefix=[association['id'],association['desired_generation']]
        suffix=prefix
    text=repo._json_field(db,'candidate.payload','text')
    # Every fact pins its own decision, including pages without a continuation.
    token="page.policy_id || ':' || page.candidate_id || ':' || page.decision_id || ':' || CASE WHEN candidate.stage='layout' OR lower("+text+") LIKE ? THEN COALESCE((SELECT prior.candidate_id || ':' || prior.decision_id FROM page_validation_selections prior JOIN page_validation_decisions prior_decision ON prior_decision.id=prior.decision_id WHERE prior.document_sha256=page.document_sha256 AND prior.policy_id=page.policy_id AND prior.page=page.page-1 AND prior_decision.outcome='accepted'"+previous_guard+"),'missing') ELSE 'none' END"
    query='''SELECT page.page,candidate.stage,'''+token+''' AS token FROM page_validation_selections page
        JOIN page_validation_candidates candidate ON candidate.id=page.candidate_id
        JOIN page_validation_decisions decision ON decision.id=page.decision_id
        WHERE page.document_sha256=? AND page.policy_id=? AND decision.outcome='accepted' '''+current_guard
    return query,['%continua%',*prefix,document['sha256'],policy,*suffix]


def validated_tokens(db,repo,association,document,pages):
    """Read exact current decision dependencies for at most eight fact pages."""
    if (not isinstance(pages,(tuple,list)) or not 1 <= len(pages) <= 8
            or any(type(page) is not int or not 1 <= page <= 10000 for page in pages)):
        raise ValueError('Invalid fact token batch')
    policy=required_policy(db,document['sha256'])
    if policy is None:
        return None
    query,args=_query(repo,db,association,document,policy)
    rows=db.execute(query+' AND page.page IN ('+','.join('?' for _ in pages)+')',(*args,*pages)).fetchall()
    numbers=sorted({row['page'] for row in rows}|{row['page']-1 for row in rows if row['page']>1 and not row['token'].endswith((':none',':missing'))})
    if numbers:
        try:
            resolve_page_set(db,document['sha256'],policy,numbers)
        except ValueError as error:
            raise RouteChanged('Selected page validation is invalid') from error
    return {row['page']:(row['stage'],row['token']) for row in rows}


def validated_pages(db,repo,association,document,rows):
    """Resolve a bounded fact batch and its permitted predecessor text without extraction."""
    if not rows:
        return []
    policy=required_policy(db,document['sha256'])
    numbers=sorted({row['page'] for row in rows}|{row['page']-1 for row in rows if row['page']>1 and not row['token'].endswith((':none',':missing'))})
    decisions=resolve_page_set(db,document['sha256'],policy,numbers)
    pages={number:resolved_page(decision) for number,decision in decisions.items() if decision['state']=='accepted'}
    if association['unit_key'] != 'whole':
        refs=validation_refs(db,association['id'],association['desired_generation'],numbers)
        pages={page['page']:page for page in unit_validation_rows(association['id'],association['desired_generation'],document['sha256'],refs,decisions)}
    result=[]
    for row in rows:
        page=pages.get(row['page'])
        if page is None:
            continue
        previous=pages.get(row['page']-1) if not row['token'].endswith((':none',':missing')) else None
        result.append({**page,'_stage':row['stage'],'_continuation_context':row['token'],'_predecessor':previous})
    return result


def pending_validated_pages(db,repo,association,document,fact_policy,context):
    """Find eight stale or missing facts using selected decisions and exact predecessor IDs."""
    policy=required_policy(db,document['sha256'])
    query,args=_query(repo,db,association,document,policy)
    context_field=repo._json_field(db,'fact.payload','fact_context','fingerprint')
    token_field=repo._json_field(db,'fact.payload','continuation_context')
    rows=db.execute('WITH validated AS ('+query+''') SELECT validated.* FROM validated
        LEFT JOIN ingestion_page_facts fact ON fact.association_id=? AND fact.generation=?
        AND fact.page=validated.page AND fact.stage=validated.stage AND fact.policy_version=?
        AND '''+context_field+'''=? AND '''+token_field+'''=validated.token
        WHERE fact.page IS NULL ORDER BY validated.page LIMIT 8''',
        (*args,association['id'],association['desired_generation'],fact_policy,context)).fetchall()
    return validated_pages(db,repo,association,document,rows)
