"""Record and inspect append-only operator decisions about material evidence gaps."""

import re

from psycopg.types.json import Jsonb

from rebuild.extraction.queue import _identity, StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.repair.vision_review_evidence import charged_attempt, gap_anchor, header_continuity, official_correction
from rebuild.repair.vision_store import _assessment, _fresh, _prepared_pixel


def _claims(value):
    if type(value) is not list or not 1 <= len(value) <= 16:
        raise ValueError('One to sixteen cited affected claims required')
    for item in value:
        if (type(item) is not dict or set(item) != {'claim_id', 'label'}
                or not isinstance(item['claim_id'], str) or not re.fullmatch(r'[a-z][a-z0-9._-]{0,95}', item['claim_id'])
                or type(item['label']) is not list or not 1 <= len(item['label']) <= 12
                or any(type(word) is not str or not 1 <= len(word) <= 40 or not word.isprintable()
                       or any(char.isspace() for char in word) for word in item['label'])):
            raise ValueError('Bounded claim identity and exact separate source label words required')
    if len({item['claim_id'] for item in value}) != len(value):
        raise ValueError('Duplicate affected claim identity')
    return sorted(value, key=lambda item: item['claim_id'])


def _text(actor, reason):
    if (not isinstance(actor, str) or not 1 <= len(actor) <= 96 or not actor.isprintable()
            or not isinstance(reason, str) or not 1 <= len(reason) <= 500 or not reason.isprintable()
            or not actor.strip() or not reason.strip()):
        raise ValueError('Bounded operator identity and a reason required')


def _revision(value, *, allow_zero=False):
    minimum = 0 if allow_zero else 1
    if type(value) is not int or not minimum <= value < 2**63 - 1:
        raise ValueError('Bounded case revision required')


def _latest(connection, case_id):
    row = connection.execute('''SELECT revision,event,event_digest,created_at,assessment_id,lease_token
        FROM public.dentro_iaia_vision_review_event WHERE case_id=%s ORDER BY revision DESC LIMIT 1''',
        (case_id,)).fetchone()
    return None if row is None else _receipt(case_id, row)


def _receipt(case_id, row):
    revision, event, checksum, when, assessment_id, lease_token = row
    attempt = event['attempt']
    if (checksum != digest(canonical(event)) or case_id != digest(canonical(event['anchor']))
            or event['assessment_id'] != assessment_id
            or (None if attempt is None else attempt['lease_token']) != (None if lease_token is None else str(lease_token))):
        raise ValueError('Review history differs from immutable case or evidence binding')
    return {'case_id': case_id, 'revision': revision, 'event': event, 'recorded_at': when.isoformat(),
            'page_approval': False, 'fact_approval': False}


def _lock(connection, case_id):
    # There is no mutable case row to lock on first insertion.
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313068))', (case_id,))


def _append(connection, case_id, revision, event):
    attempt = event['attempt']
    row = connection.execute('''INSERT INTO public.dentro_iaia_vision_review_event
        (case_id,revision,assessment_id,lease_token,event,event_digest) VALUES (%s,%s,%s,%s,%s,%s)
        RETURNING revision,event,event_digest,created_at,assessment_id,lease_token''',
        (case_id, revision, event['assessment_id'], None if attempt is None else attempt['lease_token'],
         Jsonb(event), digest(canonical(event)))).fetchone()
    return _receipt(case_id, row)


def _prepared(connection, assessment_id, intent_id, lease_token):
    if (intent_id is None) != (lease_token is None):
        raise ValueError('Pixel intent and charged dispatch lease must be cited together')
    if intent_id is None:
        return _assessment(connection, assessment_id), None
    intent, state = _prepared_pixel(connection, intent_id)
    if intent['assessment_id'] != assessment_id:
        raise ValueError('Pixel intent is bound to a different deterministic assessment')
    return state, intent


def _selected(connection, state, intent, lease_token):
    value, expected, prepared = state
    _fresh(connection, value, expected, prepared)
    if (value['gap']['kind'] == 'mixed_failure'
            and value['deterministic_refs']['method_status'] not in ('failed', 'held')):
        raise ValueError('Mixed-region review requires an actual held or failed result')
    if (value['state'] == 'literal_unresolved') != (intent is not None):
        raise ValueError('Unresolved literal reviews require exact charged pixel evidence only')
    anchor = gap_anchor(connection, value, prepared)
    attempt = None if intent is None else charged_attempt(connection, intent, lease_token, expected['dimensions'])
    return anchor, attempt


def open_case(connection, assessment_id, claims, actor, reason, *, intent_id=None, lease_token=None):
    """Open one review case for a material unresolved gap under current evidence fences."""
    boundary(connection)
    claims = _claims(claims)
    _text(actor, reason)
    state, intent = _prepared(connection, assessment_id, intent_id, lease_token)
    with connection.transaction():
        anchor, attempt = _selected(connection, state, intent, lease_token)
        if state[0]['state'] == 'deterministic_supported':
            raise ValueError('Deterministically supported gap does not open a review case')
        case_id = digest(canonical(anchor))
        _lock(connection, case_id)
        existing = _latest(connection, case_id)
        if existing is not None:
            if existing['event']['claims'] != claims:
                raise ValueError('Existing material gap has different affected claim references')
            return {'case_id': case_id, 'revision': existing['revision'], 'new_case': False,
                    'page_approval': False, 'fact_approval': False}
        event = {'anchor': anchor, 'claims': claims, 'assessment_id': assessment_id, 'attempt': attempt,
                 'state': 'open', 'action': 'opened', 'actor': actor, 'reason': reason, 'correction': None,
                 'correction_floor': None, 'header_continuity': None}
        return {**_append(connection, case_id, 1, event), 'new_case': True}


def _check_resolution(connection, value, event):
    correction = event['correction']
    continuity = event['header_continuity']
    if correction is not None and official_correction(connection, value, event['claims'], correction['reference']) != correction:
        raise StaleWork('Stored correction differs from its current independent proof')
    if continuity is not None and header_continuity(connection, value, event['claims']) != continuity:
        raise StaleWork('Stored header review differs from its current continuity proof')


def _withdrawn_resolution(connection, value, event):
    try:
        _check_resolution(connection, value, event)
    except ValueError:
        return True
    return False


def _resolve(connection, value, old, correction):
    if correction is not None:
        proof = official_correction(connection, value, old['claims'], correction)
        floor = old['correction_floor']
        if (old['state'] != 'open' and old['correction'] is None
                or floor is not None and proof['correction_publication_date'] <= floor):
            raise ValueError('Resolving this case requires a newer official correction')
        return proof, None
    if old['state'] != 'open':
        raise ValueError('Only an open case can be resolved from retained deterministic evidence')
    if value['gap']['kind'] == 'header':
        return None, header_continuity(connection, value, old['claims'])
    if value['state'] != 'deterministic_supported' or len(old['claims']) != 1:
        raise ValueError('A single affected claim with current deterministic or official correction proof is required')
    return None, None


def _supersede(connection, old, assessment_id, value, selected, actor, reason, action, correction):
    anchor, attempt = selected
    if anchor != old['anchor']:
        raise ValueError('New evidence refers to another material gap')
    if action == 'reject' and (old['state'] != 'open' or old['assessment_id'] != assessment_id or old['attempt'] != attempt
                               or attempt is None or attempt['outcome'] != 'transcribed'):
        raise ValueError('Reject requires the current open case and its charged candidate transcription')
    if action == 'reopen':
        unchanged = (old['assessment_id'], old['attempt']) == (assessment_id, attempt)
        if value['state'] == 'deterministic_supported' or (unchanged and not _withdrawn_resolution(connection, value, old)):
            raise ValueError('Reopen requires changed unresolved evidence or a withdrawn resolution')
    proof, continuity = _resolve(connection, value, old, correction) if action == 'resolve' else (None, None)
    floor = old['correction_floor'] if proof is None else proof['correction_publication_date']
    return {**old, 'assessment_id': assessment_id, 'attempt': attempt, 'action': action, 'actor': actor,
            'reason': reason, 'state': 'resolved' if action == 'resolve' else 'open',
            'correction': proof, 'correction_floor': floor, 'header_continuity': continuity}


def review_case(connection, case_id, expected_revision, action, assessment_id, actor, reason, *,
                intent_id=None, lease_token=None, correction=None):
    """Append a cited reject, reopen or resolution against the expected current case revision."""
    boundary(connection)
    _identity(case_id)
    _revision(expected_revision)
    _text(actor, reason)
    if action not in ('reject', 'reopen', 'resolve') or (correction is not None and action != 'resolve'):
        raise ValueError('Explicit case review action required')
    state, intent = _prepared(connection, assessment_id, intent_id, lease_token)
    with connection.transaction():
        # Take evidence locks before the case lock, matching open_case.
        selected = _selected(connection, state, intent, lease_token)
        _lock(connection, case_id)
        latest = _latest(connection, case_id)
        if latest is None or latest['revision'] != expected_revision:
            raise StaleWork('Review case revision changed')
        event = _supersede(connection, latest['event'], assessment_id, state[0], selected,
                           actor, reason, action, correction)
        return _append(connection, case_id, expected_revision + 1, event)


def read_case(connection, case_id):
    """Return the current review with evidence rechecked, or a stale dependency pointer."""
    boundary(connection)
    _identity(case_id)
    selected = _latest(connection, case_id)
    if selected is None:
        raise ValueError('Unknown material review case')
    value = selected['event']
    attempt = value['attempt']
    intent, token = (None, None) if attempt is None else (attempt['intent_id'], attempt['lease_token'])
    try:
        state, pixel = _prepared(connection, value['assessment_id'], intent, token)
        with connection.transaction():
            anchor, charged = _selected(connection, state, pixel, token)
            if (anchor, charged) != (value['anchor'], attempt) or _latest(connection, case_id) != selected:
                raise StaleWork('Review evidence or revision changed during read')
            _check_resolution(connection, state[0], value)
    except ValueError:
        return {'case_id': case_id, 'revision': selected['revision'], 'evidence_current': False,
                'page_approval': False, 'fact_approval': False}
    return {**selected, 'evidence_current': True}


def case_history(connection, case_id, *, after=0, limit=16):
    """Read explicitly historical audited decisions without granting current source authority."""
    boundary(connection)
    _identity(case_id)
    _revision(after, allow_zero=True)
    if type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError('Bounded review history limit required')
    rows = connection.execute('''SELECT revision,event,event_digest,created_at,assessment_id,lease_token
        FROM public.dentro_iaia_vision_review_event WHERE case_id=%s AND revision>%s ORDER BY revision LIMIT %s''',
        (case_id, after, limit+1)).fetchall()
    return {'events': [_receipt(case_id, row) for row in rows[:limit]], 'historical_only': True,
            'next_cursor': rows[limit-1][0] if len(rows)>limit else None, 'fact_approval': False}
