"""Persist and revalidate trusted native act reviews without producing catalog facts."""
from dataclasses import asdict

from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

from rebuild.extraction.queue import _identity, StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.catalog.act_assembly import MAX_PAGES, MAX_WORDS
from rebuild.catalog.act_evidence import _native_window_locked, read_native_window
from rebuild.catalog.act_scope_policy import MAX_FRAGMENTS, bind_scope, conflicts, reviewed_locators, scope_identity


_MAX_COMPETING_SCOPES = 32
_MAX_COMPETING_PROOFS = 32
DAILY_REFERENCE_ACTOR = 'dentro:daily-official-reference:v1'


def _reviewer(actor, reason):
    if (not isinstance(actor, str) or not 1 <= len(actor) <= 120 or not actor.isprintable() or actor != actor.strip()
            or not isinstance(reason, str) or not 1 <= len(reason) <= 500 or not reason.isprintable() or not reason.strip()):
        raise ValueError('A bounded reviewer identity and review reason are required')


def _proof_id(scope_id, proof):
    return digest(canonical([scope_id, proof]))


def _validate_proof(proof_id, scope_id, proof):
    fields = {'version','source','native_policy_revision','fragments','ordered_word_digest'}
    source_fields = {'source_key','origin_id','receipt_binding','document_digest','run_id'}
    if (type(proof) is not dict or set(proof) != fields or type(proof['source']) is not dict
            or set(proof['source']) != source_fields or type(proof['native_policy_revision']) is not int
            or proof['native_policy_revision'] < 1):
        raise ValueError('Stored act review proof metadata is invalid')
    source = proof['source']
    for value in (source['origin_id'], source['document_digest'], source['run_id'], proof['ordered_word_digest']):
        _identity(value)
    locators = reviewed_locators({'version': proof['version'], 'receipt_binding': source['receipt_binding'],
                                 'fragments': proof['fragments']})
    if ([asdict(item) for item in locators.fragments] != proof['fragments']
            or scope_id != scope_identity(source['document_digest'], locators) or proof_id != _proof_id(scope_id, proof)):
        raise ValueError('Stored act review does not match its scope and proof IDs')
    return locators


def _load(connection, proof_id):
    row = connection.execute('''SELECT scope_id,document_digest,run_id,origin_id,native_policy_revision,first_page,last_page,
        proof,reviewer,reason,revoked_at FROM public.dentro_iaia_act_scope WHERE proof_id=%s''', (proof_id,)).fetchone()
    if row is None:
        raise ValueError('Unknown act review proof')
    scope_id,document,run_id,origin_id,revision,first,last,proof,actor,reason,revoked = row
    locators = _validate_proof(proof_id, scope_id, proof)
    source = proof['source']
    if ((document, run_id, origin_id, revision) != (source['document_digest'], source['run_id'],
                                                    source['origin_id'], proof['native_policy_revision'])
            or (first,last) != locators.page_bounds):
        raise ValueError('Stored act review column bindings differ from its immutable proof')
    return scope_id, proof, locators, actor, reason, revoked


def _lock_document(connection, document_digest):
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313070))', (document_digest,))


def _checkpoint_fence(connection, proof, locators):
    source = proof['source']
    first,last = locators.page_bounds
    window = _native_window_locked(connection, source['run_id'], source['origin_id'], first, last-first+1)
    if asdict(window.source) != source or window.context['policy_revision'] != proof['native_policy_revision']:
        raise StaleWork('Act review source or native policy has changed')
    checkpoints = {}
    for page in window.pages:
        if window.reasons[page] is not None:
            continue
        row = window.checkpoints[page]
        checkpoints[page] = (row[3], row[2], digest(canonical(row[5])), row[13])
    for item in locators.fragments:
        actual = checkpoints.get(item.page)
        if (actual is None or actual[:3] != (item.candidate_id,item.decision_id,item.decision_digest)
                or item.stop > actual[3]):
            raise StaleWork('Act review no longer selects the exact accepted native checkpoint')


def _possible_competitors(connection, scope_id, proof, locators):
    first,last = locators.page_bounds
    geometry = [{'page':item.page,'candidate_id':item.candidate_id,'start':item.start,'stop':item.stop}
                for item in locators.fragments]
    # Logical IDs already seal the candidate and range coordinates. Use one proof's
    # geometry per logical scope, then revalidate each selected alias independently.
    return connection.execute('''WITH target AS MATERIALIZED (
        SELECT * FROM jsonb_to_recordset(%s::jsonb) AS t(page int,candidate_id text,"start" int,"stop" int)
    ), eligible AS MATERIALIZED (
        SELECT s.proof_id,s.scope_id FROM public.dentro_iaia_act_scope s
        JOIN public.dentro_iaia_native_run n ON n.run_id=s.run_id
        JOIN public.dentro_iaia_listing_route r ON (r.source_key,r.listing_key,r.generation)=(n.source_key,n.listing_key,n.route_generation)
        WHERE s.document_digest=%s AND s.first_page BETWEEN %s AND %s AND s.last_page>=%s
          AND s.revoked_at IS NULL AND s.native_policy_revision=%s AND s.scope_id<>%s AND r.active_inputs IS NOT NULL
    ), representative AS (
        SELECT DISTINCT ON (scope_id) scope_id,proof_id FROM eligible ORDER BY scope_id,proof_id
    ), logical AS MATERIALIZED (
        SELECT e.scope_id FROM representative e JOIN public.dentro_iaia_act_scope s USING (proof_id)
        WHERE CASE
            WHEN jsonb_typeof(s.proof->'fragments') IS DISTINCT FROM 'array' THEN true
            WHEN jsonb_array_length(s.proof->'fragments') NOT BETWEEN 1 AND %s THEN true
            ELSE EXISTS (
                SELECT 1 FROM jsonb_to_recordset(s.proof->'fragments') AS f(page int,candidate_id text,"start" int,"stop" int)
                LEFT JOIN target t ON t.page=f.page
                WHERE f.page IS NULL OR f.page NOT BETWEEN s.first_page AND s.last_page
                   OR f.candidate_id IS NULL OR f.candidate_id !~ '^[0-9a-f]{64}$'
                   OR f."start" IS NULL OR f."stop" IS NULL OR f."start" < 0
                   OR f."stop" > %s OR f."start" >= f."stop"
                   OR t.candidate_id<>f.candidate_id OR (t."start"<f."stop" AND f."start"<t."stop")
            ) END
        ORDER BY e.scope_id LIMIT %s
    ), ranked AS (
        SELECT e.proof_id,e.scope_id,row_number() OVER(PARTITION BY e.scope_id ORDER BY e.proof_id) AS alias_rank
        FROM eligible e JOIN logical USING (scope_id)
    ), bounded AS (
        SELECT * FROM ranked ORDER BY alias_rank,scope_id LIMIT %s
    )
    SELECT b.proof_id,b.scope_id,s.proof,(SELECT count(*) FROM logical)
    FROM bounded b JOIN public.dentro_iaia_act_scope s USING (proof_id) ORDER BY b.alias_rank,b.scope_id''',
        (Jsonb(geometry),proof['source']['document_digest'],max(1,first-MAX_PAGES+1),last,first,
         proof['native_policy_revision'],scope_id,MAX_FRAGMENTS,MAX_WORDS,_MAX_COMPETING_SCOPES+1,
         _MAX_COMPETING_PROOFS+1)).fetchall()


def _competition_locked(connection, scope_id, proof, locators):
    rows = _possible_competitors(connection,scope_id,proof,locators)
    if rows and rows[0][3] > _MAX_COMPETING_SCOPES:
        return {'status':'pending','reason':'competing_scope_budget'}
    for proof_id,other_scope,other_proof,_ in rows[:_MAX_COMPETING_PROOFS]:
        other = _validate_proof(proof_id,other_scope,other_proof)
        if (other_proof['source']['document_digest'] != proof['source']['document_digest']
                or other_proof['native_policy_revision'] != proof['native_policy_revision'] or not conflicts(locators,other)):
            raise ValueError('Competing act review scope differs from its indexed authority')
        try:
            _checkpoint_fence(connection, other_proof, other)
        except ValueError:
            continue
        return {'status':'contested','reason':'overlapping_act_scope','competing_proof_id':proof_id}
    if len(rows) > _MAX_COMPETING_PROOFS:
        # A skipped origin can still supply current authority for an overlapping scope.
        return {'status':'pending','reason':'competing_proof_budget'}
    return {'status':'verified'}


def _stored_state_locked(connection, proof_id, proof):
    scope_id, stored, locators, actor, reason, revoked = _load(connection, proof_id)
    if revoked is not None or proof != stored:
        raise StaleWork('Act review is withdrawn or its proof changed')
    state = _competition_locked(connection, scope_id, stored, locators)
    return {**state, 'scope_id':scope_id, 'proof_id':proof_id, 'reviewer':actor, 'reason_for_review':reason,
            'proof':stored, 'fact_approval':False}


def _current_review_locked(connection, proof_id, proof):
    """Fence a prepared scope under current authority for the surrounding write transaction."""
    if (connection.info.transaction_status != TransactionStatus.INTRANS
            or connection.execute('SHOW transaction_isolation').fetchone() != ('read committed',)):
        raise ValueError('Current act authority requires a read committed transaction')
    _, stored, locators, _, _, revoked = _load(connection, proof_id)
    if revoked is not None or proof != stored:
        raise StaleWork('Act review is withdrawn or its proof changed')
    _checkpoint_fence(connection, proof, locators)
    _lock_document(connection, proof['source']['document_digest'])
    return _stored_state_locked(connection, proof_id, proof)


def _prepare(connection, run_id, origin_id, locators):
    first,last = locators.page_bounds
    snapshot = read_native_window(connection, run_id, origin_id, first_page=first, limit=last-first+1)
    return bind_scope(snapshot, locators)


def _retain_scope_locked(connection, locators, proof, actor, reason):
    source = proof['source']
    document = source['document_digest']
    scope_id = scope_identity(document,locators)
    proof_id = _proof_id(scope_id,proof)
    first,last = locators.page_bounds
    _checkpoint_fence(connection,proof,locators)
    _lock_document(connection,document)
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_act_scope
        (proof_id,scope_id,document_digest,run_id,origin_id,native_policy_revision,first_page,last_page,proof,reviewer,reason)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''', (proof_id,scope_id,document,
            source['run_id'],source['origin_id'],proof['native_policy_revision'],first,last,Jsonb(proof),actor,reason)).rowcount
    result = _stored_state_locked(connection,proof_id,proof)
    return {**result, 'new_proof':bool(inserted), 'read_time_evidence':True}


def register_scope(connection, run_id, origin_id, review, actor, reason):
    """Retain one operator-reviewed locator proof and withhold credentials while its scope is contested."""
    boundary(connection)
    _reviewer(actor, reason)
    locators = reviewed_locators(review)
    proof,_ = _prepare(connection,run_id,origin_id,locators)
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        return _retain_scope_locked(connection,locators,proof,actor,reason)


def read_scope(connection, proof_id):
    """Read one current claimed scope and include exact native words only while it is uncontested."""
    boundary(connection)
    _identity(proof_id)
    with connection.transaction():
        _, stored, locators, _, _, revoked = _load(connection,proof_id)
    if revoked is not None:
        raise StaleWork('Act review was withdrawn')
    source = stored['source']
    proof,fragments = _prepare(connection,source['run_id'],source['origin_id'],locators)
    if proof != stored:
        raise StaleWork('Act review no longer selects its immutable evidence')
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        result = _current_review_locked(connection,proof_id,proof)
    if result['status']=='verified':
        result['fragments'] = fragments
    return {**result, 'read_time_evidence':True}


def withdraw_scope(connection, proof_id, actor, reason):
    """Withdraw a nominated review once while retaining its original scope and reviewer provenance."""
    boundary(connection)
    _identity(proof_id)
    _reviewer(actor,reason)
    with connection.transaction():
        _, proof, _, _, _, _ = _load(connection,proof_id)
        _lock_document(connection,proof['source']['document_digest'])
        changed = connection.execute('''UPDATE public.dentro_iaia_act_scope SET revoked_at=clock_timestamp(),
            revoked_by=%s,revocation_reason=%s WHERE proof_id=%s AND revoked_at IS NULL''', (actor,reason,proof_id)).rowcount
        if changed:
            connection.execute('''INSERT INTO public.dentro_iaia_official_hold (kind,review_proof_id)
                VALUES ('review_withdrawn',%s)''',(proof_id,))
    return {'proof_id':proof_id,'withdrawn':bool(changed)}
