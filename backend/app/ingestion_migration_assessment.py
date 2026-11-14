"""Assess frozen duplicate evidence without authorizing queue changes."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path


_DOMAINS = ('catalog-publication', 'shared-resources')
_KINDS = ('contest_attach', 'document_link_attach')


def assess_candidate(path, snapshot_id, candidate_id, current, representative, routes, *, require_transition=True):
    """Return a non-authorizing assessment of one frozen duplicate candidate."""
    if not all(isinstance(value, str) and value for value in (snapshot_id, candidate_id)):
        raise ValueError('Snapshot and candidate IDs are required')
    if type(require_transition) is not bool or not isinstance(current, dict) or not isinstance(representative, dict) or not isinstance(routes, dict):
        raise ValueError('Current rows and route transition must be objects')
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            meta = db.execute('SELECT * FROM metadata').fetchall()
            if len(meta) != 1 or meta[0]['snapshot_id'] != snapshot_id or meta[0]['complete'] != 1 or meta[0]['duplicates_complete'] != 1:
                raise ValueError('A matching complete manifest is required')
            metadata = dict(meta[0])
            duplicate = db.execute('SELECT * FROM duplicates WHERE id=?', (candidate_id,)).fetchone()
            if duplicate is None:
                return _defer('candidate_not_in_frozen_selection')
            duplicate = dict(duplicate)
            kept_id = duplicate['retained_id']
            if not isinstance(kept_id, str) or not kept_id or kept_id == candidate_id:
                return _defer('invalid_representative')
            if db.execute('SELECT 1 FROM duplicates WHERE id=?', (kept_id,)).fetchone():
                return _defer('representative_also_candidate')
            rows = db.execute('SELECT id,original,decision FROM jobs WHERE id IN (?,?)', (candidate_id, kept_id)).fetchall()
    except (sqlite3.Error, OSError, IndexError) as error:
        raise ValueError('Incompatible or unavailable manifest') from error
    if not isinstance(metadata['upper_id'], str) or not isinstance(metadata['source_snapshot'], str):
        raise ValueError('Invalid frozen selection boundary')
    if len(rows) != 2:
        return _defer('missing_frozen_rows')
    try:
        frozen = {row['id']: json.loads(row['original']) for row in rows}
        decisions = {row['id']: json.loads(row['decision']) for row in rows}
        candidate, kept = frozen[candidate_id], frozen[kept_id]
        cp, kp = json.loads(candidate['payload']), json.loads(kept['payload'])
    except (ValueError, KeyError, TypeError):
        return _defer('malformed_frozen_evidence')
    if not isinstance(candidate, dict) or not isinstance(kept, dict) or not isinstance(cp, dict) or not isinstance(kp, dict):
        return _defer('malformed_frozen_evidence')
    if candidate.get('id') != candidate_id or kept.get('id') != kept_id:
        return _defer('frozen_identity_mismatch')
    if candidate_id > metadata['upper_id'] or kept_id > metadata['upper_id']:
        return _defer('outside_frozen_boundary')
    if duplicate['reason'] != 'same_queued_attachment_payload' or any(
        not isinstance(decisions[key], dict) or decisions[key].get('classification') != 'ambiguous'
        for key in (candidate_id, kept_id)
    ):
        return _defer('unsupported_evidence')
    if candidate.get('kind') not in _KINDS or candidate.get('kind') != kept.get('kind'):
        return _defer('kind_equivalence_unproven')
    try:
        equal = json.dumps(cp, sort_keys=True, allow_nan=False) == json.dumps(kp, sort_keys=True, allow_nan=False)
    except (ValueError, TypeError):
        return _defer('malformed_frozen_evidence')
    if not equal or any(not isinstance(cp.get(key), str) or not cp[key] for key in ('origin_key', 'resource_key')):
        return _defer('payload_mismatch')
    if candidate.get('state') != 'queued' or kept.get('state') != 'queued':
        return _defer('frozen_state_not_queued')
    if current != candidate or representative != kept:
        return _defer('current_rows_changed')
    if any(row.get('lease_until') is not None or row.get('lease_token') is not None for row in (current, representative)):
        return _defer('lease_requires_review')
    if require_transition and not _paused_transition(routes):
        return _defer('route_transition_unproven')
    return {'disposition': 'requires_destination_proof', 'retirement_authorized': False,
            'reason': duplicate['reason'], 'candidate_id': candidate_id, 'representative_id': kept_id,
            'snapshot_id': snapshot_id, 'upper_id': metadata['upper_id'], 'source_snapshot': metadata['source_snapshot'],
            'candidate_original': candidate, 'representative_original': kept, 'payload': cp,
            'candidate_decision': decisions[candidate_id], 'representative_decision': decisions[kept_id],
            'route_transition': routes, 'destination': None}


def _paused_transition(routes):
    for key in _DOMAINS:
        transition = routes.get(key)
        if not isinstance(transition, dict):
            return False
        before, after = transition.get('before'), transition.get('after')
        if not isinstance(before, dict) or not isinstance(after, dict):
            return False
        epoch = before.get('epoch')
        if before.get('mode') != 'legacy' or type(epoch) is not int or epoch < 0:
            return False
        if after.get('mode') != 'paused' or type(after.get('epoch')) is not int or after['epoch'] != epoch + 1:
            return False
    return True


def _defer(reason):
    return {'disposition': 'deferred', 'retirement_authorized': False, 'reason': reason}
