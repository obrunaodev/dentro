"""Fence a state contest opening against its paired issuer and native proofs."""

from rebuild.extraction.queue import StaleWork, _identity, _policy
from rebuild.institutions.sync import boundary
from rebuild.catalog.act_evidence import read_native_window
from rebuild.catalog.act_scope import _current_review_locked, read_scope
from rebuild.catalog.handoff_canonical_issuer import _prepare_current, _recheck_current
from rebuild.catalog.handoff_contest_policy import derive_handoff_opening


def with_current_handoff_opening(connection, proof_id, binding_id, operation, pending):
    """Perform one opening identity operation while both current authorities stay locked."""
    boundary(connection)
    _identity(proof_id)
    binding = _prepare_current(connection,binding_id)
    scope = read_scope(connection,proof_id)
    if scope['status']!='verified':
        return pending(proof_id,'reviewed_scope_unavailable')
    proof = scope['proof']
    source = proof['source']
    window = read_native_window(connection,source['run_id'],source['origin_id'],first_page=1,limit=1)
    observation = derive_handoff_opening(scope,window,binding)
    if observation is None:
        return pending(proof_id,'unsupported_scoped_identity')
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        # Native readers take the policy before the C route. Preserve that order
        # when also fencing the seed, directory and gazette checkpoint.
        if _policy(connection)!=proof['native_policy_revision']:
            raise StaleWork('Opening proof uses a superseded native policy')
        _recheck_current(connection,binding)
        current = _current_review_locked(connection,proof_id,proof)
        if current['status']!='verified':
            return pending(proof_id,'reviewed_scope_unavailable')
        return operation(connection,proof_id,proof,observation)
