"""Compare a stored historical reference with the committed native policy in iaia."""

from rebuild.listings.store import boundary

from .wire import UUID, check


_LOOKUP = '''WITH head AS (
    SELECT sequence,revision,native_policy_revision FROM public.dentro_iaia_official_outbox
    WHERE contest_id=%s ORDER BY revision DESC LIMIT 1
), policy AS (
    SELECT revision,rule_version FROM public.dentro_iaia_native_policy ORDER BY revision DESC LIMIT 1
)
SELECT h.sequence,h.revision,h.native_policy_revision,w.sequence,p.revision,p.rule_version
FROM (SELECT 1) snapshot LEFT JOIN head h ON TRUE LEFT JOIN policy p ON TRUE
LEFT JOIN public.dentro_iaia_official_withdrawal w ON w.reference_sequence=h.sequence'''


def _policy_status(reference, stored, withdrawal, current, rule):
    if reference is None:
        return 'missing_reference'
    if withdrawal is not None:
        return 'reference_withdrawn'
    if current is None:
        return 'missing_native_policy'
    # Native extraction's current policy lookup supports rule version 1.
    if rule != 1:
        return 'unsupported_native_policy'
    return 'native_policy_matches' if stored == current else 'requires_requalification'


def read_official_native_freshness(connection, contest_id):
    """Report only the stored historical head's native policy comparison on iaia."""
    boundary(connection)
    check(contest_id, UUID)
    with connection.transaction():
        reference,revision,stored,withdrawal,current,rule = connection.execute(_LOOKUP,(contest_id,)).fetchone()
    return {'contest_id':contest_id,'status':_policy_status(reference,stored,withdrawal,current,rule),
            'reference_sequence':reference,'reference_revision':revision,'withdrawal_sequence':withdrawal,
            'stored_native_policy_revision':stored,'current_native_policy_revision':current,
            'current_native_rule_version':rule}
