"""Persist typed offering observations under the exact current contest and role review fences."""

from dataclasses import asdict
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.extraction.queue import _identity, StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.catalog.act_evidence import _bounded_payloads, _native_window_locked, _project_pages
from rebuild.catalog.act_identity_store import _prepare, _with_current
from rebuild.catalog.act_scope import _current_review_locked
from rebuild.catalog.contest_identity_store import _existing as _existing_opening
from rebuild.catalog.contest_opening import derive_opening
from rebuild.catalog.offering_policy import derive_regime, derive_role, regime_applies_to_role, same_opening_block
from rebuild.catalog.reviewed_reference_scope import lock_reference_scope
from rebuild.catalog.role_matching import ReviewedFact, match_offering


def _pending(role_id, reason):
    return {'status':'pending','role_proof_id':role_id,'offering_id':None,'reason':reason}


def _result(association_id, offering_id, observation):
    return {'status':'assigned','association_id':association_id,'offering_id':str(offering_id),
            'observation':observation,'lifecycle':'verification_pending','selection_eligible':False}


def _existing(connection, association_id, observation):
    stored = connection.execute('''SELECT offering_id,observation,observation_digest
        FROM public.dentro_iaia_offering WHERE association_id=%s''',(association_id,)).fetchone()
    if stored is None:
        return None
    offering_id,previous,checksum = stored
    if digest(canonical(previous)) != checksum or previous != observation:
        raise ValueError('Stored offering association differs from current reviewed evidence')
    return _result(association_id,offering_id,observation)


def _assign(connection, association_id, observation, _opening, _opening_observation):
    contest_id = observation['contest_id']
    lock_reference_scope(connection,contest_id)
    role = observation['role']
    code = role['designation']['code']
    key = digest(canonical([contest_id,code]))
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313073))',(key,))
    previous = _existing(connection,association_id,observation)
    if previous is not None:
        return previous
    anchor = connection.execute('''SELECT association_id,offering_id,observation,observation_digest
        FROM public.dentro_iaia_offering WHERE contest_id=%s AND anchor_role_code=%s''',
        (contest_id,code)).fetchone()
    if anchor is None:
        anchor_id,offering_id = association_id,uuid4()
    else:
        anchor_id,offering_id,first,checksum = anchor
        if digest(canonical(first)) != checksum:
            raise ValueError('Stored offering anchor does not match its immutable observation')
        fields = ('scope_id','designation','literal_sha256')
        if any(first['role'][field] != role[field] for field in fields):
            return _pending(observation['role_proof_id'],'conflicting_offering_proof')
    connection.execute('''INSERT INTO public.dentro_iaia_offering
        (association_id,offering_id,anchor_association_id,contest_id,role_code,opening_proof_id,role_proof_id,
         regime_proof_id,observation,observation_digest) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (association_id,offering_id,anchor_id,contest_id,code,observation['opening_proof_id'],
         observation['role_proof_id'],observation['regime_proof_id'],Jsonb(observation),digest(canonical(observation))))
    return _result(association_id,offering_id,observation)


def _same_page(left, right):
    first, second = left['fragments'][0], right['fragments'][0]
    fields = ('page','candidate_id','decision_id','decision_digest')
    return (left['source'] == right['source'] and left['native_policy_revision'] == right['native_policy_revision']
            and all(first[field] == second[field] for field in fields))


def _companions_current(connection, children, role_proof):
    for proof_id,proof in children:
        if not _same_page(proof,role_proof):
            return 'opening_and_offering_require_same_current_page'
        if _current_review_locked(connection,proof_id,proof)['status'] != 'verified':
            return 'reviewed_scope_unavailable'
    return None


def _page_words(connection, proof):
    source = proof['source']
    locator = proof['fragments'][0]
    page = locator['page']
    window = _native_window_locked(connection,source['run_id'],source['origin_id'],page,1)
    if asdict(window.source)!=source or window.context['policy_revision']!=proof['native_policy_revision']:
        raise StaleWork('Offering page differs from its current source and native policy')
    if window.reasons[page] is not None:
        return None
    payloads = _bounded_payloads(connection,[window.checkpoints[page]])
    selected = _project_pages(window.pages,window.checkpoints,window.reasons,payloads,window.context)[0]
    if selected['state']!='native_evidence':
        return None
    if any(selected[key]!=locator[key] for key in ('candidate_id','decision_id','decision_digest')):
        raise StaleWork('Offering page no longer selects its exact reviewed checkpoint')
    return selected['words']


def _with_offering(connection, opening_id, role_id, regime_id, operation):
    boundary(connection)
    for proof_id in (opening_id,role_id) if regime_id is None else (opening_id,role_id,regime_id):
        _identity(proof_id)
    def pending(_proof_id,reason):
        return _pending(role_id,reason)

    opening,opening_obs = _prepare(connection,opening_id,derive_opening,pending)
    if opening is None:
        return opening_obs
    companions = [(opening_id,opening)]
    regime_obs, regime_range = None,None
    if regime_id is not None:
        regime,regime_obs = _prepare(connection,regime_id,derive_regime,pending)
        if regime is None:
            return regime_obs
        companions.append((regime_id,regime))
        regime_range = regime['fragments'][0]

    def apply(connection,proof_id,proof,role_obs):
        problem = _companions_current(connection,companions,proof)
        if problem is not None:
            return _pending(proof_id,problem)
        contest = _existing_opening(connection,opening_id,opening_obs)
        if contest is None:
            return _pending(proof_id,'contest_identity_unassigned')
        words = _page_words(connection,proof)
        declaration, heading = opening['fragments'][0],proof['fragments'][0]
        if words is None or not same_opening_block(words,declaration,heading):
            return _pending(proof_id,'opening_block_unproven')
        if regime_obs is not None:
            if not regime_applies_to_role(words,declaration,heading,regime_range):
                return _pending(proof_id,'regime_applicability_unproven')
            # The current C2 proof holds the same seed lock that guards institution registry writes.
            issuer = connection.execute('''SELECT government_level FROM public.dentro_iaia_institution
                WHERE institution_id=%s''',(opening_obs['issuer']['institution_id'],)).fetchone()
            if issuer!=('federal',):
                return _pending(proof_id,'federal_issuer_unverified')
        admission = None if regime_obs is None else {**regime_obs,'admission':'concurso_estatutario','jurisdiction':'federal'}
        association_id = digest(canonical([1,opening_id,proof_id,regime_id]))
        observation = {'version':1,'contest_id':contest['contest_id'],'opening_proof_id':opening_id,
                       'role_proof_id':proof_id,'regime_proof_id':regime_id,'role':role_obs,'regime':admission,
                       'workplace':None}
        # A dependent catalog write needs the exact opening while its review lock is still held.
        return operation(connection,association_id,observation,opening,opening_obs)

    return _with_current(connection,role_id,apply,derive=derive_role,pending=_pending)


def assign_offering(connection, opening_proof_id, role_proof_id, *, regime_proof_id=None):
    """Allocate or reuse the offering ID and append its exact current associations."""
    return _with_offering(connection,opening_proof_id,role_proof_id,regime_proof_id,_assign)


def read_offering(connection, opening_proof_id, role_proof_id, *, regime_proof_id=None):
    """Read a stored offering through its exact current opening, role and optional regime proof."""
    def lookup(connection,association_id,observation,_opening,_opening_observation):
        return _existing(connection,association_id,observation) or _pending(role_proof_id,'offering_unassigned')
    return _with_offering(connection,opening_proof_id,role_proof_id,regime_proof_id,lookup)


def match_reviewed_offering(connection, opening_proof_id, role_proof_id, preference, vocabulary, *, regime_proof_id=None):
    """Match the current stored offering using only its cited title, specialty and statute."""
    result = read_offering(connection,opening_proof_id,role_proof_id,regime_proof_id=regime_proof_id)
    if result['status'] != 'assigned':
        return result
    offering_id,observation = result['offering_id'],result['observation']
    role = observation['role']['designation']
    facts = (ReviewedFact(offering_id,role_proof_id,'title',role['title']),
             ReviewedFact(offering_id,role_proof_id,'specialty',role['specialty']))
    if regime_proof_id is not None:
        facts += (ReviewedFact(offering_id,regime_proof_id,'admission',observation['regime']['admission']),)
    return {**result,'match':asdict(match_offering(offering_id,facts,preference,vocabulary))}
