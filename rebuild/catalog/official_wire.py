"""Validate bounded, official catalog revision packets separately from the v1 lane codec."""

from datetime import date, datetime

# Package tools and the flat catalog image each share their own v1 wire module.
if __package__:
    from .wire import ContractError, DIGEST, MAX_WIRE_BYTES, REV, UUID, canonical, check, digest, load_wire
else:
    from wire import ContractError, DIGEST, MAX_WIRE_BYTES, REV, UUID, canonical, check, digest, load_wire


VERSION = '2.0.0'
AREA_FREE_VERSION = '2.3.0'
_ENVELOPE = {
    'schema_version': ('enum', VERSION),
    'message_id': UUID,
    'kind': ('enum', 'catalog_revision'),
    'subject': ('enum', 'iaia-transfer'),
    'audience': ('enum', 'vps-transfer'),
    'stream': ('enum', 'iaia-events'),
    'sequence': REV,
    'payload_digest': DIGEST,
}
_DATE = ('str', 10, 10, r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
_UTC = ('str', 27, 27, r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z')
_NUMBER = ('int', 1, 9999)
_ROLE_LABEL = ('str', 1, 96, r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9 ,().'/-]*")
_DOU_SECTIONS = {1: 515, 2: 529, 3: 530}
_SOURCE = {
    'kind': ('enum', 'diario_oficial_da_uniao'),
    'document_digest': DIGEST,
    'origin_id': DIGEST,
    'receipt_binding': DIGEST,
    'qualification_id': DIGEST,
    'received_at': _UTC,
    'published_on': _DATE,
    'section': ('int', 1, 3),
    'printed_page': ('int', 1, 100_000),
    'source_url': ('str', 1, 256, r'[!-~]+'),
}
_PROOF = {
    'review_proof_id': DIGEST,
    'physical_page': ('int', 1, 2000),
    'start': ('int', 0, 11_999),
    'stop': ('int', 1, 12_000),
    'candidate_id': DIGEST,
    'decision_id': DIGEST,
    'decision_digest': DIGEST,
}
_OFFERING_SCOPE = {'kind': ('enum', 'offering'), 'act_id': UUID, 'offering_id': UUID}
_CONTEST_SCOPE = {'kind': ('enum', 'contest'), 'act_id': UUID}
_OPENING = {
    'kind': ('enum', 'opening'),
    'issuer_id': ('str', 76, 76, r'institution:[0-9a-f]{64}'),
    'number': _NUMBER,
    'signed_on': _DATE,
    'act_date_evidence': ('enum', 'printed_heading'),
    'proof': _PROOF,
}
_OFFERING = {'code': _NUMBER, 'title': _ROLE_LABEL, 'area': _ROLE_LABEL,
             'specialty': _ROLE_LABEL, 'proof': _PROOF}
_REFERENCE_VIEW = {
    'tier': 'historical_reference',
    'lifecycle': 'verification_pending',
    'it_status': 'unresolved',
    'territorial_match': 'unresolved',
    'workplace': None,
    'selection_eligible': False,
}
_IDENTITY_CHANGES = {
    'alias': ('canonical_contest_id', UUID),
    'merge': ('surviving_contest_id', UUID),
    'split': ('successor_contest_ids', ('list', 2, 8, UUID)),
}
_BASE = {'contest_id': UUID, 'revision': REV, 'source_checked_at': _UTC, 'source': _SOURCE}
_REFERENCE = {**_BASE, 'variant': ('enum', 'reference'), 'effective_scope': _OFFERING_SCOPE,
              'opening': _OPENING, 'offering': _OFFERING}
_AREA_FREE_REFERENCE = {**_REFERENCE,'offering':{**_OFFERING,'area':('null',)}}
_RETRACTION = {**_BASE, 'proof': _PROOF}


def _source(source, checked_at):
    try:
        published = date.fromisoformat(source['published_on'])
        received = datetime.fromisoformat(source['received_at'])
        checked = datetime.fromisoformat(checked_at)
    except ValueError as error:
        raise ContractError('catalog: invalid official date or timestamp') from error
    if published > received.date() or received > checked:
        raise ContractError('catalog: invalid publication, receipt and check order')
    journal = _DOU_SECTIONS[source['section']]
    day = f'{published.day:02d}%2F{published.month:02d}%2F{published.year:04d}'
    expected = ('https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess'
                f'&data={day}&jornal={journal}&pagina={source["printed_page"]}')
    if source['source_url'] != expected:
        raise ContractError('catalog: source URL differs from the official page locator')
    return published


def _proof(proof):
    if proof['start'] >= proof['stop']:
        raise ContractError('catalog: empty or reversed native word range')


def _reference(payload):
    # Equality alone would admit integer 0 as a boolean.
    view = payload.get('view')
    if (type(view) is not dict or view != _REFERENCE_VIEW
            or any(type(view[key]) is not type(expected) for key, expected in _REFERENCE_VIEW.items())):
        raise ContractError('catalog: exact unresolved historical view required')

    published = _source(payload['source'], payload['source_checked_at'])
    opening, offering = payload['opening'], payload['offering']
    try:
        signed = date.fromisoformat(opening['signed_on'])
    except ValueError as error:
        raise ContractError('catalog: invalid signed date') from error
    if signed > published:
        raise ContractError('catalog: signed date is later than publication')
    if any(label != label.rstrip() for label in (offering[key] for key in ('title','area','specialty')) if label is not None):
        raise ContractError('catalog: offering labels must be trimmed')

    opening_proof, offering_proof = opening['proof'], offering['proof']
    for proof in (opening_proof, offering_proof):
        _proof(proof)
    checkpoint = ('physical_page', 'candidate_id', 'decision_id', 'decision_digest')
    if (opening_proof['review_proof_id'] == offering_proof['review_proof_id']
            or opening_proof['stop'] > offering_proof['start']
            or any(opening_proof[key] != offering_proof[key] for key in checkpoint)):
        raise ContractError('catalog: opening and offering require disjoint ordered reviews on one native checkpoint')


def _retraction(payload, variant):
    scope = payload.get('effective_scope')
    if type(scope) is not dict:
        raise ContractError('catalog: effective scope required')
    if variant == 'withdrawal':
        scope_rule = _OFFERING_SCOPE if scope.get('kind') == 'offering' else _CONTEST_SCOPE
        check(payload, {**_RETRACTION, 'variant': ('enum', variant), 'effective_scope': scope_rule,
                        'reason': ('enum', 'amendment_unresolved', 'correction', 'source_withdrawn')})
    else:
        change = payload.get('change')
        kind = change.get('kind') if type(change) is dict else None
        if type(kind) is not str or kind not in _IDENTITY_CHANGES:
            raise ContractError('catalog: unsupported identity correction')
        target_key, target_rule = _IDENTITY_CHANGES[kind]
        check(payload, {**_RETRACTION, 'variant': ('enum', variant), 'effective_scope': _CONTEST_SCOPE,
                        'change': {'kind': ('enum', kind), target_key: target_rule}})
        target = change[target_key]
        ids = target if kind == 'split' else [target]
        if len(set(ids)) != len(ids) or set(ids) & {payload['contest_id'], scope['act_id']}:
            raise ContractError('catalog: distinct identity correction targets required')
    _source(payload['source'], payload['source_checked_at'])
    _proof(payload['proof'])


def _validate_payload(payload, reference_rule, *, reference_only=False):
    variant = payload.get('variant') if type(payload) is dict else None
    if variant == 'reference':
        check({key: value for key, value in payload.items() if key != 'view'}, reference_rule)
        _reference(payload)
    elif not reference_only and variant in ('withdrawal', 'identity_correction'):
        _retraction(payload, variant)
    else:
        raise ContractError('catalog: unsupported official revision variant')

    scope = payload['effective_scope']
    ids = [payload['contest_id'], scope['act_id']]
    if scope['kind'] == 'offering':
        ids.append(scope['offering_id'])
    if len(set(ids)) != len(ids):
        raise ContractError('catalog: contest, act and offering IDs must be distinct')
    return payload


def validate_payload(payload):
    """Validate the exact 2.0 official reference, withdrawal or identity correction variant."""
    return _validate_payload(payload,_REFERENCE)


def validate_area_free_payload(payload):
    """Validate a historical reference whose offering has no printed Área."""
    return _validate_payload(payload,_AREA_FREE_REFERENCE,reference_only=True)


def reference_version(payload):
    """Return the wire version for an assembled historical reference."""
    return AREA_FREE_VERSION if payload['offering']['area'] is None else VERSION


def validate_reference_payload(payload, version):
    """Validate a stored reference against its committed envelope version."""
    if version == AREA_FREE_VERSION:
        return validate_area_free_payload(payload)
    if version == VERSION and type(payload) is dict and payload.get('variant') == 'reference':
        return validate_payload(payload)
    raise ContractError('catalog: unsupported historical reference')


def _validate_envelope(message, envelope, validate):
    if type(message) is not dict or set(message) != {*envelope, 'payload'}:
        raise ContractError('envelope: exact object keys required')
    check({key: message[key] for key in envelope}, envelope)
    payload = validate(message['payload'])
    if digest(payload) != message['payload_digest']:
        raise ContractError('envelope: payload digest mismatch')
    if len(canonical(message)) > MAX_WIRE_BYTES:
        raise ContractError('envelope: too large')
    return message


def validate_envelope(message):
    """Validate the exact 2.0 shape, locked route and canonical payload digest."""
    return _validate_envelope(message,_ENVELOPE,validate_payload)


def validate_area_free_envelope(message):
    """Validate the exact 2.3 envelope for a historical reference with no printed Área."""
    envelope = {**_ENVELOPE,'schema_version':('enum',AREA_FREE_VERSION)}
    return _validate_envelope(message,envelope,validate_area_free_payload)


def decode_envelope(raw):
    """Parse bounded UTF-8 bytes and validate exactly one official v2 revision."""
    return validate_envelope(load_wire(raw))
