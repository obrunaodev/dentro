"""Share exact-policy page resolution across caches, planners and publication readers."""
import hashlib

from .page_validation_store import resolve_pages, _hash
from .ingestion_storage import IngestionContention
from .ingestion_routes import RouteChanged


class ResolvedValidation(dict):
    """Mark resolver-produced checks inside readers; database permissions enforce their trust."""


class MissingValidationRequirement(RouteChanged):
    """Keep a previously enrolled PDF closed when its policy requirement is lost."""


class PendingValidation(dict):
    """Mark an extracted candidate that is waiting for its required policy decision."""


def lock_document_validation(db, digest, exclusive=False, blocking=True):
    """Serialize policy/selection changes against a document reader snapshot."""
    _hash(digest)
    if type(exclusive) is not bool or type(blocking) is not bool:
        raise ValueError('Invalid document lock mode')
    if hasattr(db,'raw'):
        key=int.from_bytes(hashlib.sha256(('page-validation-document:'+digest).encode()).digest()[:8],'big',signed=True)
        if exclusive and not blocking:
            if not db.execute('SELECT pg_try_advisory_xact_lock(?)',(key,)).fetchone()[0]:
                raise IngestionContention('Page validation is being updated')
        elif exclusive:
            db.execute('SELECT pg_advisory_xact_lock(?)',(key,))
        # Source readers may already own evidence rows; waiting would invert the validator's lock order.
        elif not db.execute('SELECT pg_try_advisory_xact_lock_shared(?)',(key,)).fetchone()[0]:
            raise IngestionContention('Page validation is being updated')
    elif not db.in_transaction:
        db.execute('BEGIN')


def required_policy(db, digest):
    """Return the document's required policy or the explicit unmigrated legacy mode."""
    lock_document_validation(db,digest)
    row = db.execute('SELECT policy_id FROM page_validation_requirements WHERE document_sha256=?', (digest,)).fetchone()
    if row is not None:
        return row['policy_id']
    # Enrollment is append-only and precedes candidates. Candidates also cover
    # retained history created before this ledger existed.
    enrolled=db.execute('SELECT 1 FROM page_validation_enrollments WHERE document_sha256=?',(digest,)).fetchone()
    if enrolled is None:
        enrolled=db.execute('SELECT 1 FROM page_validation_candidates WHERE document_sha256=? LIMIT 1',(digest,)).fetchone()
    if enrolled is not None:
        raise MissingValidationRequirement('Current PDF validation requirement is missing')
    return None


def selected_pages(db, digest, policy_id, first, total):
    """Read bounded decision batches without invoking parsers or policy assessment."""
    if (type(first) is not int or not 1 <= first <= 10000 or type(total) is not int
            or not 0 <= total <= 10000 or first+total-1 > 10000):
        raise ValueError('Invalid document decision range')
    result = {}
    for start in range(first,first+total,128):
        result.update(resolve_pages(db,digest,policy_id,start,min(128,first+total-start)))
    return result


def resolved_page(decision):
    """Expose a selected accepted candidate with its exact decision citation."""
    if not isinstance(decision,dict) or decision.get('state') != 'accepted':
        raise ValueError('An accepted decision is required')
    validation = ResolvedValidation({'accepted':True,'reason':decision['reason'],'stage':decision['stage'],
        'candidate_id':decision['candidate_id'],'decision_id':decision['decision_id'],
        'selection_generation':decision['selection_generation'],'policy_id':decision['policy_id']})
    if 'document_bounds' in decision:
        validation['document_bounds'] = decision['document_bounds']
    return {**decision['candidate'],'validation':validation,'_page_stage':decision['stage']}
