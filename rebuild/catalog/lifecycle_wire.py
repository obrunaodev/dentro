"""Validate cited contest lifecycle snapshots on the official transfer lane."""

from rebuild.events.act_snapshots_evidence import (
    IT_STATUSES, LIFECYCLES, UFS, chronology, collective_closure_allowed, collective_lifecycle,
    effective_lifecycle, homologations_match_openings, validate_evidence,
)

if __package__:
    from .official_wire import _ENVELOPE
    from rebuild.delivery.contract import ContractError, ID, MAX_WIRE_BYTES, REV, UUID, canonical, check, digest
else:
    from official_wire import _ENVELOPE
    from rebuild.delivery.contract import ContractError, ID, MAX_WIRE_BYTES, REV, UUID, canonical, check, digest


VERSION = '2.5.0'
_PUBLIC_FACTS = frozenset({'it_status', 'workplace_ufs', 'workplace_cities', 'role_workplaces', 'history_it', 'organizer', 'collective_authorizations',
                           'collective_authorization_evidence', 'role_homologation', 'whole_homologation'})
_UF = ('enum', *sorted(UFS))
_BENEFICIARY = {
    'institution_id': ID,
    'name': ('str', 1, 160, r'[^\x00-\x1f\x7f\ud800-\udfff]+'),
    'level': ('enum', 'federal', 'state', 'municipal'),
    'power': ('enum', 'executive', 'legislative', 'judiciary', 'independent'),
    'jurisdiction_uf': _UF,
    'jurisdiction_city': ('str', 7, 7, r'[0-9]{7}'),
}


def public_snapshot(snapshot):
    """Validate a projection limited to explicitly transferable act facts."""
    return validate_payload({**snapshot, 'acts': [
        {**act, 'facts': {key: value for key, value in act['facts'].items() if key in _PUBLIC_FACTS}}
        for act in snapshot['acts']
    ]})


def validate_payload(payload):
    """Require one beneficiary and a bounded history with typed public findings."""
    keys = {'contest_id', 'revision', 'beneficiary', 'lifecycle', 'acts', 'it_status', 'workplace_ufs'}
    if type(payload) is not dict or set(payload) != keys:
        raise ContractError('lifecycle: exact snapshot keys required')
    check(payload['contest_id'], UUID)
    check(payload['revision'], REV)
    check(payload['lifecycle'], ('enum', *LIFECYCLES))
    check(payload['it_status'], ('enum', *IT_STATUSES))
    return _history(payload)


def _history(payload):
    beneficiary, workplaces, acts = (payload[key] for key in ('beneficiary', 'workplace_ufs', 'acts'))
    if type(beneficiary) is not dict or type(acts) is not list or not 1 <= len(acts) <= 32:
        raise ContractError('lifecycle: beneficiary and bounded act history required')
    check(beneficiary, {key: ('null',) if key not in ('institution_id', 'name') and beneficiary.get(key) is None
                        else rule for key, rule in _BENEFICIARY.items()})
    check(workplaces, ('null',) if workplaces is None else ('list', 1, len(UFS), _UF))
    if workplaces is not None and len(set(workplaces)) != len(workplaces):
        raise ContractError('lifecycle: repeated workplace UF')
    known = set()
    current = None
    it_status = 'unresolved'
    workplace_ufs = None
    combined = {}
    try:
        for act in acts:
            key, _ = validate_evidence(act)
            facts = act['facts']
            if (key in known or act['beneficiary']['institution_id'] != beneficiary['institution_id']
                    or set(facts) - _PUBLIC_FACTS):
                raise ContractError('lifecycle: repeated act, differing beneficiary or unsupported facts')
            known.add(key)
            for field, value in act['beneficiary'].items():
                if value is not None or field not in combined:
                    combined[field] = value
            if (stage := effective_lifecycle(act)) is not None:
                current = stage
            it_status = facts.get('it_status', it_status)
            workplace_ufs = facts.get('workplace_ufs', workplace_ufs)
    except (ValueError, UnicodeError) as error:
        raise ContractError('lifecycle: invalid cited act') from error
    if any('whole_homologation' in act['facts'] for act in acts):
        if not homologations_match_openings(acts) or acts != sorted(acts, key=chronology):
            raise ContractError('lifecycle: homologation differs from the documented opening or chronology')
    current = collective_lifecycle(current, acts)
    if (current, combined, it_status, workplace_ufs) != (payload['lifecycle'], beneficiary, payload['it_status'], workplaces):
        raise ContractError('lifecycle: current findings differ from cited acts')
    if current == 'finalized' and not collective_closure_allowed(acts):
        raise ContractError('lifecycle: collective role coverage is incomplete')
    return payload


def validate_envelope(message):
    """Validate one official lifecycle packet and its immutable payload digest."""
    if type(message) is not dict or 'payload' not in message:
        raise ContractError('lifecycle: missing snapshot')
    payload = validate_payload(message['payload'])
    check({key: value for key, value in message.items() if key != 'payload'},
          {**_ENVELOPE, 'schema_version': ('enum', VERSION)})
    if len(canonical(message)) > MAX_WIRE_BYTES or digest(payload) != message['payload_digest']:
        raise ContractError('lifecycle: snapshot digest or size mismatch')
    return message
