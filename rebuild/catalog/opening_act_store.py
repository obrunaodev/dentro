"""Assign a typed official act to the exact reviewed opening of a durable contest."""

from uuid import UUID

from rebuild.catalog.act_identity_store import _assign_locked, _existing as _existing_act, _pending
from rebuild.catalog.contest_identity_store import _existing as _existing_contest, with_current_contest_opening
from rebuild.catalog.offering_store import _existing as _existing_offering, _with_offering
from rebuild.catalog.reviewed_reference_scope import lock_reference_scope


def _contest_id(value):
    if isinstance(value,str):
        parsed = UUID(value)
        if str(parsed) != value:
            raise ValueError('Canonical contest UUID required')
    else:
        parsed = value
    if type(parsed) is not UUID or parsed.version != 4:
        raise ValueError('Opaque contest UUIDv4 required')
    return str(parsed)


def _observation(proof_id, proof, opening, contest_id):
    issuer, title = opening['issuer'], opening['opening']
    return {'version':1,'scope_id':opening['scope_id'],'qualification_id':opening['qualification_id'],
            'source':opening['source'],'publication':opening['publication'],
            'identity':{'kind':'opening','issuer_id':issuer['institution_id'],'issuer':issuer['name'],
                        'number':title['number'],'act_identifier':title['identifier'],'act_date':title['act_date'],
                        'act_date_evidence':'printed_heading','subject':opening['subject'],'contest_id':contest_id},
            'evidence_scope':'opening_declaration','literal_sha256':opening['declaration_sha256'],
            'citation':{'kind':'reviewed_native_words','review_proof_id':proof_id,'fragments':proof['fragments'],
                        'native_policy_revision':proof['native_policy_revision']}}


def _read(connection, proof_id, observation):
    act = _existing_act(connection,proof_id,observation)
    linked = connection.execute('''SELECT act_id FROM public.dentro_iaia_opening_act
        WHERE opening_proof_id=%s''',(proof_id,)).fetchone()
    if act is None and linked is None:
        return _pending(proof_id,'opening_act_unassigned')
    if act is None or linked is None or str(linked[0]) != act['act_id']:
        raise ValueError('Stored opening act differs from its exact contest association')
    return {**act,'contest_id':observation['identity']['contest_id'],'contest_linkage':'assigned'}


def _assign(connection, proof_id, proof, observation):
    lock_reference_scope(connection,observation['identity']['contest_id'])
    result = _assign_locked(connection,proof_id,proof,observation)
    if result['status'] != 'assigned':
        return result
    connection.execute('''INSERT INTO public.dentro_iaia_opening_act (opening_proof_id,act_id)
        VALUES (%s,%s) ON CONFLICT (opening_proof_id) DO NOTHING''',(proof_id,result['act_id']))
    linked = _read(connection,proof_id,observation)
    return {**linked,'association':result['association']}


def _for_contest(connection, contest_id, proof_id, operation, issuer_binding_id):
    expected = _contest_id(contest_id)

    def apply(connection,proof_id,proof,opening):
        current = _existing_contest(connection,proof_id,opening)
        if current is None:
            return _pending(proof_id,'contest_identity_unassigned')
        if current['contest_id'] != expected:
            return _pending(proof_id,'contest_mismatch')
        return operation(connection,proof_id,proof,_observation(proof_id,proof,opening,expected))

    return with_current_contest_opening(connection,proof_id,apply,pending=_pending,
                                        issuer_binding_id=issuer_binding_id)


def assign_opening_act(connection, contest_id, opening_proof_id, *, issuer_binding_id=None):
    """Atomically assign an opening act ID and link it to its current exact contest."""
    return _for_contest(connection,contest_id,opening_proof_id,_assign,issuer_binding_id)


def read_opening_act(connection, contest_id, opening_proof_id, *, issuer_binding_id=None):
    """Read the assigned opening act through its current exact contest proof."""
    def lookup(connection,proof_id,_proof,observation):
        return _read(connection,proof_id,observation)
    return _for_contest(connection,contest_id,opening_proof_id,lookup,issuer_binding_id)


def with_current_opening_act(connection, contest_id, opening_proof_id, role_proof_id, operation, *, regime_proof_id=None):
    """Run operation(connection, act, offering) while the exact opening and offering authority stays locked."""
    expected = _contest_id(contest_id)
    if not callable(operation):
        raise ValueError('A transactional opening act operation is required')

    def apply(connection,association_id,observation,opening,opening_observation):
        if observation['contest_id'] != expected:
            return _pending(opening_proof_id,'contest_mismatch')
        offering = _existing_offering(connection,association_id,observation)
        if offering is None:
            return _pending(opening_proof_id,'offering_unassigned')
        act = _read(connection,opening_proof_id,_observation(opening_proof_id,opening,opening_observation,expected))
        if act['status'] != 'assigned':
            return act
        return operation(connection,act,offering)

    return _with_offering(connection,opening_proof_id,role_proof_id,regime_proof_id,apply)
