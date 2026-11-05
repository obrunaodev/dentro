"""Decide active discovery separately from access to retained contest records."""
from .lifecycle import refresh_lifecycle


def catalog_eligibility(item, now=None):
    """Return a reproducible admission decision without deleting historical evidence."""
    if not isinstance(item, dict):
        raise ValueError('Invalid catalog eligibility input')
    lifecycle = refresh_lifecycle(item, now)
    if lifecycle.get('ingestion_version') == 2:
        decision = lifecycle['decision']
        return {'cancelled': decision['stage'] == 'cancelled', 'eligible': decision['inclusion'] == 'active',
                'reason': decision['reason'], 'stage': lifecycle['stage'], 'as_of': lifecycle['as_of'],
                'evidence': lifecycle['evidence'], 'interruption_evidence': lifecycle['interruption_evidence']}
    reason = lifecycle['basis']
    stage = lifecycle['stage']
    eligible = stage in ('authorized', 'registration_open')
    if stage == 'published':
        # An undated old edital is not evidence that applications are still possible.
        eligible = lifecycle['registration_not_started']
        reason = 'upcoming_registration' if eligible else 'registration_status_unknown'
    if lifecycle.get('schedule_interrupted'):
        eligible, reason = False, 'official_schedule_interruption'
    if lifecycle.get('conflicts'):
        eligible, reason = False, 'conflicting_official_dates'
    cancelled = bool(lifecycle.get('cancellation_confirmed'))
    if cancelled:
        eligible, reason = False, 'official_cancellation'
    return {'cancelled': cancelled, 'eligible': eligible, 'reason': reason, 'stage': stage,
            'as_of': lifecycle['as_of'], 'evidence': lifecycle['evidence'],
            'interruption_evidence': lifecycle.get('interruption_evidence', [])}


def visible_catalog(items, saved_ids=(), view='active', now=None):
    """Select active opportunities or an account's retained records using the same policy."""
    if not isinstance(items, list) or view not in ('active', 'followed', 'history'):
        raise ValueError('Invalid catalog view')
    saved = set(saved_ids)
    selected = []
    for item in items:
        decision = catalog_eligibility(item, now)
        retained = item['id'] in saved
        history = decision['stage'] == 'finalized' or decision['cancelled']
        include = (decision['eligible'] if view == 'active' else
                   retained and (history if view == 'history' else not history))
        if include:
            selected.append({**item, 'lifecycle': refresh_lifecycle(item, now),
                             'catalog_eligibility': decision, 'profile_analysis_allowed': decision['eligible'], 'followed': retained})
    return selected
