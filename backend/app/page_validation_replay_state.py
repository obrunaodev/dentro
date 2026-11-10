"""Version replay inputs using decision metadata, without reading PDF bodies."""
import hashlib
import json

from .page_validation_readers import required_policy


def validation_stamp(db, digest):
    """Pin current document selections without waiting behind an inverted evidence lock."""
    if not isinstance(digest,str) or len(digest)!=64:
        raise ValueError('Invalid validation replay digest')
    policy=required_policy(db,digest)
    if policy is None:
        return None
    rows=db.execute('''SELECT page,candidate_id,decision_id FROM page_validation_selections
        WHERE document_sha256=? AND policy_id=? ORDER BY page LIMIT 10001''',(digest,policy)).fetchall()
    if len(rows)>10000:
        raise ValueError('Validation replay exceeds physical page limit')
    return {'document_sha256':digest,'policy_id':policy,'stamp':hashlib.sha256(json.dumps([dict(row) for row in rows],sort_keys=True,separators=(',',':')).encode()).hexdigest()}


def validation_replay_current(db, edition):
    """Reject release when another selection or policy replaced the replay's inputs."""
    target=edition.get('validation_replay')
    return target is None or target==validation_stamp(db,edition['document']['sha256'])
