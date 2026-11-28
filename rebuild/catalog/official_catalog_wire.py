"""Dispatch supported official catalog envelopes to their exact codecs."""

if __package__:
    from . import availability_wire, joint_reference_wire, lifecycle_wire, official_hold_wire, official_wire, replacement_wire
    from rebuild.delivery.contract import ContractError
else:
    import availability_wire
    import joint_reference_wire
    import lifecycle_wire
    import official_hold_wire
    import official_wire
    import replacement_wire
    from rebuild.delivery.contract import ContractError


_VALIDATORS = {
    official_wire.VERSION: official_wire.validate_envelope,
    official_hold_wire.VERSION: official_hold_wire.validate_envelope,
    replacement_wire.VERSION: replacement_wire.validate_envelope,
    official_wire.AREA_FREE_VERSION: official_wire.validate_area_free_envelope,
    availability_wire.VERSION: availability_wire.validate_envelope,
    lifecycle_wire.VERSION: lifecycle_wire.validate_envelope,
    official_wire.MULTIPAGE_VERSION: official_wire.validate_multipage_envelope,
    joint_reference_wire.VERSION: joint_reference_wire.validate_envelope,
}
VERSIONS = tuple(_VALIDATORS)


def validate_envelope(message):
    """Validate one supported official version without coercing its payload."""
    version = message.get('schema_version') if type(message) is dict else None
    if type(version) is not str or version not in _VALIDATORS:
        raise ContractError('Unsupported official catalog version')
    return _VALIDATORS[version](message)
