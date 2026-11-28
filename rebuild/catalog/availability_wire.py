"""Validate source-qualified availability observations independently of official act stages."""

from datetime import date

from rebuild.events.act_snapshots_evidence import act_key
from rebuild.core.urls import source_url

if __package__:
    from .official_wire import _ENVELOPE
    from rebuild.delivery.contract import ContractError, DIGEST, MAX_WIRE_BYTES, UUID, canonical, check, digest
else:
    from official_wire import _ENVELOPE
    from rebuild.delivery.contract import ContractError, DIGEST, MAX_WIRE_BYTES, UUID, canonical, check, digest


VERSION = '2.6.0'
_REASONS = {
    'ongoing': ('official_portal_active_membership',),
    'withheld': ('official_portal_homologados_membership', 'official_portal_terminal_caption_conflict'),
}
_URL = ('str', 1, 2048, r'[!-~]+')
_SOURCE = {'url': _URL, 'document_digest': DIGEST}
_REQUIRED = {'identity', 'source_identity', 'observed_on', 'state', 'reason', 'observation_source', 'proof_id'}


def _source(value, *, opening=False):
    rule = _SOURCE
    if opening and type(value) is dict:
        rule = {**rule, 'official_gazette_url': ('null',) if value.get('official_gazette_url') is None else _URL}
    check(value, rule)
    source_url(value['url'])
    gazette = value.get('official_gazette_url')
    if gazette is not None:
        source_url(gazette)


def validate_evidence(evidence):
    """Require an exact opening identity, dated status and retained first-party evidence locator."""
    if type(evidence) is not dict or set(evidence) != _REQUIRED:
        raise ContractError('availability: exact observation keys required')
    check(evidence['state'], ('enum', *_REASONS))
    check(evidence['reason'], ('enum', *_REASONS[evidence['state']]))
    check(evidence['proof_id'], DIGEST)
    check(evidence['observed_on'], ('str', 10, 10, r'[0-9]{4}-[0-9]{2}-[0-9]{2}'))
    try:
        act_key(evidence['identity'])
        observed = date.fromisoformat(evidence['observed_on'])
        opening = date.fromisoformat(evidence['identity']['signed_on'])
        _source(evidence['source_identity'], opening=True)
        _source(evidence['observation_source'])
    except (ValueError, UnicodeError) as error:
        raise ContractError('availability: invalid opening identity, date or source locator') from error
    if evidence['identity']['kind'] != 'edital' or observed < opening:
        raise ContractError('availability: observation must follow its opening edital')
    return evidence


def validate_envelope(message):
    """Validate the exact signed availability payload and its public lane routing."""
    if type(message) is not dict or 'payload' not in message:
        raise ContractError('availability: missing observation')
    payload = message['payload']
    if type(payload) is not dict or set(payload) != {'contest_id', 'observation'}:
        raise ContractError('availability: exact payload keys required')
    check(payload['contest_id'], UUID)
    validate_evidence(payload['observation'])
    check({key: value for key, value in message.items() if key != 'payload'},
          {**_ENVELOPE, 'schema_version': ('enum', VERSION)})
    if len(canonical(message)) > MAX_WIRE_BYTES or digest(payload) != message['payload_digest']:
        raise ContractError('availability: payload digest or size mismatch')
    return message


def matches_opening(act, evidence):
    """Allow availability to govern only the exact accepted opening and original bytes."""
    source = evidence['source_identity']
    return (act['identity'] == evidence['identity'] and act['lifecycle'] in ('edital_published', 'registration_open')
            and act['published_on'] <= evidence['observed_on']
            and all(act['source'][field] == source[field] for field in ('url', 'document_digest')))
