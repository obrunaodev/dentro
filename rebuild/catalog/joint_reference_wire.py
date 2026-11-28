"""Validate a historical opening jointly issued by several documented bodies."""

from datetime import date

from rebuild.core.urls import source_url

if __package__:
    from .official_wire import JOINT_REFERENCE_VERSION, _DAILY_SOURCE, _DATE, _ENVELOPE, _OFFERING_SCOPE, _REFERENCE_VIEW, _ROLE_LABEL
    from .official_wire import _daily_source, _validate_envelope
    from rebuild.delivery.contract import ContractError, DIGEST, REV, UUID, check
else:
    from official_wire import JOINT_REFERENCE_VERSION, _DAILY_SOURCE, _DATE, _ENVELOPE, _OFFERING_SCOPE, _REFERENCE_VIEW, _ROLE_LABEL
    from official_wire import _daily_source, _validate_envelope
    from rebuild.delivery.contract import ContractError, DIGEST, REV, UUID, check

from rebuild.events.act_snapshots_evidence import IT_STATUSES


VERSION = JOINT_REFERENCE_VERSION
_BODY = {'name': ('str', 1, 160, r'[^\s\x00-\x1f\x7f\ud800-\udfff][^\x00-\x1f\x7f\ud800-\udfff]*'),
         'acronym': ('str', 2, 20, r'[A-Z]{2,20}')}
_SOURCE = {**{key: rule for key, rule in _DAILY_SOURCE.items() if key not in
              ('origin_id', 'receipt_binding', 'qualification_id', 'page_count')},
           'publisher': _BODY, 'gazette_body_digest': DIGEST,
           'original_url': ('str', 1, 512, r'[!-~]+')}
_PAYLOAD = {
    'variant': ('enum', 'reference'), 'contest_id': UUID, 'revision': REV,
    'source_checked_at': _DAILY_SOURCE['received_at'], 'source': _SOURCE,
    'effective_scope': _OFFERING_SCOPE,
    'opening': {'kind': ('enum', 'opening'), 'issuers': ('list', 2, 5, _BODY),
                'jurisdiction': ('str', 7, 17, r'federal|state:[0-9]{2}|municipal:[0-9]{7}'),
                'number': ('int', 1, 999999), 'edition_year': ('int', 2000, 2099), 'signed_on': _DATE},
    'offering': {'code': ('null',), 'title': _ROLE_LABEL, 'area': ('null',), 'specialty': ('null',)},
}


def validate_payload(payload):
    """Require independent provenance fields and a non-selectable historical opening view."""
    view = payload.get('view') if type(payload) is dict else None
    if (type(view) is not dict or view.get('it_status') not in IT_STATUSES
            or {**view, 'it_status': 'unresolved'} != _REFERENCE_VIEW
            or any(type(view[key]) is not type(expected) for key, expected in _REFERENCE_VIEW.items())):
        raise ContractError('joint reference: historical view required')
    check({key: value for key, value in payload.items() if key != 'view'}, _PAYLOAD)
    source, opening, scope = (payload[key] for key in ('source', 'opening', 'effective_scope'))
    published = _daily_source(source, payload['source_checked_at'])
    try:
        signed = date.fromisoformat(opening['signed_on'])
        source_url(source['original_url'])
    except ValueError as error:
        raise ContractError('joint reference: invalid opening date or original URL') from error
    if (signed.year != opening['edition_year'] or signed > published or not source['original_url'].endswith('.pdf')
            or source['original_url'] == source['source_url']):
        raise ContractError('joint reference: conflicting opening and publication locators')
    issuers = opening['issuers']
    if (any(body['name'] != body['name'].strip() for body in [*issuers, source['publisher']])
            or payload['offering']['title'] != payload['offering']['title'].rstrip()
            or len({body['name'].casefold() for body in issuers}) != len(issuers)
            or len({body['acronym'] for body in issuers}) != len(issuers)
            or len({payload['contest_id'], scope['act_id'], scope['offering_id']}) != 3):
        raise ContractError('joint reference: distinct issuers and scope IDs required')
    return payload


def validate_envelope(message):
    """Validate a joint historical reference in the ordered event lane."""
    return _validate_envelope(message, {**_ENVELOPE, 'schema_version': ('enum', VERSION)}, validate_payload)
