"""Assemble an official reference payload from the current opening and offering evidence."""

from dataclasses import asdict
from datetime import datetime, timezone

from rebuild.extraction.queue import StaleWork
from rebuild.catalog.act_evidence import _native_window_locked
from rebuild.catalog.act_scope import _load
from rebuild.catalog.official_wire import reference_version, validate_reference_payload
from rebuild.catalog.opening_act_store import with_current_opening_act
from rebuild.delivery.contract import ContractError


def _locator(proof_id, fragments):
    if len(fragments) != 1 or fragments[0]['part'] != 0:
        raise ContractError('Official reference requires one reviewed native word range per citation')
    fragment = fragments[0]
    return {'review_proof_id':proof_id,'physical_page':fragment['page'],
            **{field:fragment[field] for field in ('start','stop','candidate_id','decision_id','decision_digest')}}


def _source(connection, observation, physical_page):
    source = observation['source']
    publication = observation['publication']
    source_url = publication['source_url']
    window = _native_window_locked(connection,source['run_id'],source['origin_id'],physical_page,1)
    receipt = window.provenance['current_receipt']
    if (asdict(window.source) != source or window.reasons[physical_page] is not None
            or receipt['source_url'] != source_url or receipt['final_url'] != source_url):
        raise StaleWork('Official reference differs from its current origin receipt or native checkpoint')
    if publication['gazette_name'] != 'Diário Oficial da União':
        raise ContractError('Official reference requires reviewed DOU publication evidence')
    received = datetime.fromisoformat(receipt['acquired_at'])
    received_at = received.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')
    return {'kind':'diario_oficial_da_uniao','document_digest':source['document_digest'],
            'origin_id':source['origin_id'],'receipt_binding':source['receipt_binding'],
            'qualification_id':observation['qualification_id'],'received_at':received_at,
            'published_on':publication['publication_date'],'section':int(publication['section']),
            'printed_page':publication['page'],'source_url':source_url}


def _reference(connection, act, offering, revision):
    observation, offer = act['observation'],offering['observation']
    citation, identity = observation['citation'],observation['identity']
    role_id = offer['role_proof_id']
    role_scope,role_proof,_,_,_,revoked = _load(connection,role_id)
    role = offer['role']
    if (revoked is not None or role_scope != role['scope_id'] or role_proof['source'] != observation['source']
            or role['qualification_id'] != observation['qualification_id']
            or role_proof['native_policy_revision'] != citation['native_policy_revision']):
        raise StaleWork('Official reference role differs from its current opening evidence')
    if not identity['number'].isascii() or not identity['number'].isdecimal():
        raise ContractError('Official reference requires a numeric opening edition')
    opening = _locator(citation['review_proof_id'],citation['fragments'])
    source = _source(connection,observation,opening['physical_page'])
    payload = {
        'variant':'reference','contest_id':act['contest_id'],'revision':revision,
        # Acquisition is the persisted source check. A replay only rechecks its current authority.
        'source_checked_at':source['received_at'],'source':source,
        'effective_scope':{'kind':'offering','act_id':act['act_id'],'offering_id':offering['offering_id']},
        'opening':{'kind':identity['kind'],'issuer_id':identity['issuer_id'],'number':int(identity['number']),
                   'signed_on':identity['act_date'],'act_date_evidence':identity['act_date_evidence'],'proof':opening},
        'offering':{**role['designation'],'proof':_locator(role_id,role_proof['fragments'])},
        'view':{'tier':'historical_reference','lifecycle':offering['lifecycle'],'it_status':'unresolved',
                'territorial_match':'unresolved','workplace':offer['workplace'],
                'selection_eligible':offering['selection_eligible']},
    }
    return validate_reference_payload(payload,reference_version(payload))


def with_official_reference(connection, contest_id, opening_proof_id, role_proof_id, operation, *,
                            revision, regime_proof_id=None):
    """Call operation(connection, payload) with a validated packet and the E3a proof locks held."""
    if not callable(operation):
        raise ValueError('A transactional official reference operation is required')

    def apply(connection,act,offering):
        role = offering['observation']['role']
        if role['designation']['area'] is None and 'numbered_heading' not in role:
            # Area-free publication currently requires the verified complete numbered role group.
            return {'status':'pending','contest_id':act['contest_id'],'reason':'official_reference_area_unprinted'}
        selected_revision = revision(connection) if callable(revision) else revision
        payload = _reference(connection,act,offering,selected_revision)
        return operation(connection,payload)

    return with_current_opening_act(connection,contest_id,opening_proof_id,role_proof_id,apply,
                                    regime_proof_id=regime_proof_id)
