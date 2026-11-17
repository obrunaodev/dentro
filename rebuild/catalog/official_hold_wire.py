"""Validate catalog 2.1 authority withdrawals without changing the 2.0 codec."""

if __package__:
    from . import official_wire
    from .wire import ContractError, DIGEST, MAX_WIRE_BYTES, REV, canonical, check, digest, load_wire
else:
    import official_wire
    from wire import ContractError, DIGEST, MAX_WIRE_BYTES, REV, canonical, check, digest, load_wire


VERSION = '2.1.0'
_ENVELOPE = {**official_wire._ENVELOPE,'schema_version':('enum',VERSION)}
_AUTHORITY_HOLD = {**official_wire._RETRACTION,'variant':('enum','withdrawal'),
                   'effective_scope':official_wire._OFFERING_SCOPE,'reason':('enum','authority_hold'),
                   'cause':{'kind':('enum','review_withdrawn','route_revoked','route_replaced'),
                            'reference_revision':REV,'reference_payload_digest':DIGEST}}


def validate_payload(payload):
    """Accept only an exact offering-scoped authority withdrawal of the immediately prior revision."""
    check(payload,_AUTHORITY_HOLD)
    if payload['revision'] != payload['cause']['reference_revision']+1:
        raise ContractError('catalog: authority withdrawal must follow its referenced revision')
    scope = payload['effective_scope']
    if len({payload['contest_id'],scope['act_id'],scope['offering_id']}) != 3:
        raise ContractError('catalog: contest, act and offering IDs must be distinct')
    official_wire._source(payload['source'],payload['source_checked_at'])
    official_wire._proof(payload['proof'])
    return payload


def validate_reference_binding(payload, reference):
    """Verify that the withdrawal preserves the prior reference, source and exact permitted citation."""
    validate_payload(payload)
    official_wire.validate_payload(reference)
    if reference['variant'] != 'reference':
        raise ContractError('catalog: authority withdrawal requires a prior reference')
    cause = payload['cause']
    fields = ('contest_id','effective_scope','source','source_checked_at')
    if (any(payload[field] != reference[field] for field in fields)
            or cause['reference_revision'] != reference['revision']
            or cause['reference_payload_digest'] != digest(reference)):
        raise ContractError('catalog: authority withdrawal differs from its referenced payload')
    proofs = [reference['opening']['proof']]
    if cause['kind']=='review_withdrawn':
        proofs.append(reference['offering']['proof'])
    if payload['proof'] not in proofs:
        raise ContractError('catalog: authority withdrawal requires an exact prior citation')
    return payload


def validate_envelope(message):
    """Validate the route, version and canonical digest of an authority withdrawal."""
    if type(message) is not dict or set(message) != {*_ENVELOPE,'payload'}:
        raise ContractError('envelope: exact object keys required')
    check({key:message[key] for key in _ENVELOPE},_ENVELOPE)
    payload = validate_payload(message['payload'])
    if digest(payload) != message['payload_digest']:
        raise ContractError('envelope: payload digest mismatch')
    if len(canonical(message)) > MAX_WIRE_BYTES:
        raise ContractError('envelope: too large')
    return message


def decode_envelope(raw):
    """Parse a bounded canonical authority withdrawal from wire bytes."""
    return validate_envelope(load_wire(raw))
