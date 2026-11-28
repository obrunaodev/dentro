"""Assign opaque act IDs to exact current reviewed evidence in iaia."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.extraction.queue import _identity, StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.listings.direct_authority import ADAPTER
from rebuild.institutions.sync import boundary
from rebuild.catalog.act_identity_policy import authority_key, derive_observation, exact_identity, independent_publication, publication_endpoint
from rebuild.catalog.act_scope import _current_review_locked, read_scope


_MAX_MIRROR_PROOFS = 32


def _source_configuration(connection, run_id):
    row = connection.execute('''SELECT s.inputs->'direct' FROM public.dentro_iaia_native_run n
        JOIN public.dentro_iaia_listing_scan s ON s.scan_id=n.scan_id
        WHERE n.run_id=%s AND s.inputs->>'adapter'=%s''',(run_id,ADAPTER)).fetchone()
    return row[0] if row is not None else None


def _pending(proof_id, reason):
    return {'status':'pending','review_proof_id':proof_id,'act_id':None,'reason':reason,'contest_linkage':'pending'}


def _result(proof_id, act_id, observation, association):
    return {'status':'assigned','review_proof_id':proof_id,'act_id':str(act_id),'association':association,
            'observation':observation,'contest_linkage':'pending','fact_approval':False}


def _prepare(connection, proof_id, derive, pending):
    scope = read_scope(connection,proof_id)
    if scope['status'] != 'verified':
        return None,pending(proof_id,'reviewed_scope_unavailable')
    source = scope['proof']['source']
    direct = _source_configuration(connection,source['run_id'])
    if direct is None:
        return None,pending(proof_id,'unsupported_source_authority')
    observation = derive(direct['qualification_id'],direct['policy'],scope)
    if observation is None:
        return None,pending(proof_id,'unsupported_scoped_identity')
    return scope['proof'],observation


def _checked_observation(key, observation, checksum):
    if digest(canonical(observation)) != checksum or authority_key(observation) != key:
        raise ValueError('Stored act identity differs from its immutable observation')
    return observation


def _existing(connection, proof_id, observation):
    row = connection.execute('''SELECT act_id,observation,observation_digest,authority_key FROM public.dentro_iaia_act_identity
        WHERE review_proof_id=%s''',(proof_id,)).fetchone()
    if row is None:
        return None
    act_id,stored,checksum,saved_key = row
    key = saved_key if observation['identity']['kind']=='opening' else authority_key(observation)
    if _checked_observation(key,stored,checksum) != observation:
        raise StaleWork('An assigned act proof no longer replays its exact authority')
    return _result(proof_id,act_id,observation,'replayed')


def _same_scope(connection, key, canonical_id, observation):
    return connection.execute('''SELECT a.observation,a.observation_digest
        FROM public.dentro_iaia_act_identity a JOIN public.dentro_iaia_act_scope s ON s.proof_id=a.review_proof_id
        WHERE a.authority_key=%s AND a.canonical_proof_id=%s AND s.scope_id=%s
        ORDER BY a.review_proof_id LIMIT 1''',(key,canonical_id,observation['scope_id'])).fetchone()


def _same_body(connection, key, canonical_id, observation):
    return connection.execute('''SELECT 1 FROM public.dentro_iaia_act_identity a
        JOIN public.dentro_iaia_act_scope s ON s.proof_id=a.review_proof_id
        WHERE a.authority_key=%s AND a.canonical_proof_id=%s AND s.document_digest=%s LIMIT 1''',
        (key,canonical_id,observation['source']['document_digest'])).fetchone() is not None


def _mirror_rows(connection, key, canonical_id, source, revision):
    return connection.execute('''SELECT a.review_proof_id,a.observation,a.observation_digest,s.proof
        FROM public.dentro_iaia_act_identity a JOIN public.dentro_iaia_act_scope s ON s.proof_id=a.review_proof_id
        JOIN public.dentro_iaia_native_run n ON n.run_id=s.run_id
        JOIN public.dentro_iaia_listing_route r ON (r.source_key,r.listing_key,r.generation)=(n.source_key,n.listing_key,n.route_generation)
        WHERE a.authority_key=%s AND a.canonical_proof_id=%s AND r.active_inputs IS NOT NULL
          AND s.revoked_at IS NULL AND s.native_policy_revision=%s AND n.source_key<>%s AND s.origin_id<>%s
          AND s.document_digest<>%s AND s.proof#>>'{source,receipt_binding}'<>%s
        ORDER BY a.review_proof_id LIMIT %s''',(key,canonical_id,revision,source['source_key'],source['origin_id'],
            source['document_digest'],source['receipt_binding'],_MAX_MIRROR_PROOFS+1)).fetchall()


def _changed_publication(connection, key, canonical_id, observation):
    rows = connection.execute('''SELECT DISTINCT observation#>>'{publication,source_url}' AS source_url
        FROM public.dentro_iaia_act_identity WHERE authority_key=%s AND canonical_proof_id=%s
        ORDER BY source_url LIMIT %s''',(key,canonical_id,_MAX_MIRROR_PROOFS+1)).fetchall()
    try:
        incoming = publication_endpoint(observation['publication']['source_url'])
        if any(publication_endpoint(url)==incoming for (url,) in rows):
            return 'changed_body_same_publication'
    except ValueError:
        return 'unverified_publication_provenance'
    return 'mirror_proof_budget' if len(rows)>_MAX_MIRROR_PROOFS else None


def _mirror_status(connection, key, canonical_id, proof, observation):
    changed = _changed_publication(connection,key,canonical_id,observation)
    if changed is not None:
        return changed
    rows = _mirror_rows(connection,key,canonical_id,observation['source'],proof['native_policy_revision'])
    for other_id,other,checksum,other_proof in rows[:_MAX_MIRROR_PROOFS]:
        if (not exact_identity(observation,_checked_observation(key,other,checksum))
                or other['source'] != other_proof['source']):
            return 'conflicting_act_identity'
        if not independent_publication(observation,other):
            continue
        try:
            current = _current_review_locked(connection,other_id,other_proof)
        except ValueError:
            continue
        direct = _source_configuration(connection,other['source']['run_id'])
        if current['status']=='verified' and direct is not None and direct['qualification_id']==other['qualification_id']:
            return 'mirror'
    return 'mirror_proof_budget' if len(rows)>_MAX_MIRROR_PROOFS else 'current_independent_mirror_required'


def _opening_anchors(connection, contest_id, key):
    rows = connection.execute('''SELECT review_proof_id,act_id,observation,observation_digest,authority_key
        FROM public.dentro_iaia_act_identity WHERE review_proof_id=canonical_proof_id
          AND observation#>>'{identity,kind}'='opening' AND observation#>>'{identity,contest_id}'=%s
        ORDER BY canonical_proof_id LIMIT 2''',(contest_id,)).fetchall()
    if any(row[4]!=key for row in rows):
        raise ValueError('Stored opening act key differs from its assigned contest proof')
    return [row[:4] for row in rows]


def _match(connection, proof_id, proof, key, observation):
    identity = observation['identity']
    if identity['kind']=='opening':
        # The opening caller has already verified this exact E1 contest under the proof locks.
        anchors = _opening_anchors(connection,identity['contest_id'],key)
    else:
        anchors = connection.execute('''SELECT review_proof_id,act_id,observation,observation_digest
            FROM public.dentro_iaia_act_identity WHERE authority_key=%s AND review_proof_id=canonical_proof_id
            ORDER BY canonical_proof_id LIMIT 2''',(key,)).fetchall()
    if not anchors:
        return uuid4(),proof_id,'new'
    if len(anchors)>1:
        return None,None,'competing_act_identities'
    canonical_id,act_id,first,checksum = anchors[0]
    if not exact_identity(observation,_checked_observation(key,first,checksum)):
        return None,None,'conflicting_act_identity'
    same = _same_scope(connection,key,canonical_id,observation)
    if same is not None:
        if not exact_identity(observation,_checked_observation(key,*same)):
            return None,None,'conflicting_act_identity'
        return act_id,canonical_id,'same_scope'
    if _same_body(connection,key,canonical_id,observation):
        return None,None,'conflicting_same_document_scope'
    if observation['identity']['kind']=='opening':
        return None,None,'opening_scope_match_required'
    state = _mirror_status(connection,key,canonical_id,proof,observation)
    return (act_id,canonical_id,state) if state=='mirror' else (None,None,state)


def _assign_locked(connection, proof_id, proof, observation):
    key = authority_key(observation)
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313071))',(key,))
    prior = _existing(connection,proof_id,observation)
    if prior is not None:
        return prior
    act_id,canonical_id,association = _match(connection,proof_id,proof,key,observation)
    if act_id is None:
        return _pending(proof_id,association)
    connection.execute('''INSERT INTO public.dentro_iaia_act_identity
        (review_proof_id,act_id,canonical_proof_id,authority_key,observation,observation_digest)
        VALUES (%s,%s,%s,%s,%s,%s)''',(proof_id,act_id,canonical_id,key,Jsonb(observation),digest(canonical(observation))))
    return _result(proof_id,act_id,observation,association)


def _with_current(connection, proof_id, operation, *, derive=derive_observation, pending=_pending):
    boundary(connection)
    _identity(proof_id)
    proof,observation = _prepare(connection,proof_id,derive,pending)
    if proof is None:
        return observation
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        scoped = _current_review_locked(connection,proof_id,proof)
        if scoped['status'] != 'verified':
            return pending(proof_id,'reviewed_scope_unavailable')
        direct = _source_configuration(connection,observation['source']['run_id'])
        if direct is None or direct['qualification_id'] != observation['qualification_id']:
            raise StaleWork('Reviewed identity authority changed before commit')
        return operation(connection,proof_id,proof,observation)


def assign_act_identity(connection, proof_id):
    """Allocate or reuse an opaque act ID under the verified source and reviewed scope locks."""
    return _with_current(connection,proof_id,_assign_locked)


def read_act_identity(connection, proof_id):
    """Read one previously assigned act through its current reviewed scope proof."""
    def lookup(connection,proof_id,proof,observation):
        previous = _existing(connection,proof_id,observation)
        return previous if previous is not None else _pending(proof_id,'act_identity_unassigned')
    return _with_current(connection,proof_id,lookup)
