"""Advance the SEPLAG-to-Diário handoff from settled gallery checkpoints."""

from datetime import date, timedelta
from pathlib import Path
import time

from rebuild.institutions.source import canonical, digest
from rebuild.listings import date_range, range_mg_edition_handoff, range_store
from rebuild.listings.pilot_schedule import PROFILES, ROOTS
from rebuild.listings.range_members import TRANSIENT
from rebuild.listings.range_mg_sweep import ROOT_ID, _gallery_tasks, verify_gallery_receipt


PHASE = 'mg_edition_handoff'
RECEIPT_ROOT = 'mg-gallery-edition-handoff'
_RECHECK_DAYS = 14
_MAX_INSPECTED = 16
_MAX_DOWNLOADS = 4
_RETRYABLE = TRANSIENT | {'http_429', 'http_500', 'mg_edition_exact_day_unverified'}
_STRUCTURAL_GAPS = {'mg_edition_original_gallery_row_unverified', 'mg_edition_numbered_opening_unverified'}


def _plan(connection, root, window, work, observation, sweep):
    roster_run, gallery_run = (sweep[key] for key in ('roster_run_id', 'run_id'))
    roster_id = date_range.run_identity([root], window, 'mg-gallery-roster-v1-' + observation)
    roster = range_store.previous(connection, roster_run, ROOT_ID, window[0])
    if roster is None or roster_run != roster_id or 'gallery_roster' not in roster[3]:
        raise ValueError('Scheduled SEPLAG handoff lacks its exact roster checkpoint')
    _, source, checksum, payload = roster
    if source != digest(canonical([*root, window[0].isoformat()])):
        raise ValueError('Scheduled SEPLAG handoff differs from its roster input')
    tasks = _gallery_tasks(root, payload['gallery_roster'], window, (work / 'bodies').resolve(),
                           checksum, payload['requests'])
    plan_id = date_range.run_identity(tasks, window, 'mg-gallery-v1-' + observation + '-' + checksum)
    if len(tasks) != sweep['task_count'] or plan_id != gallery_run:
        raise ValueError('Scheduled SEPLAG handoff differs from the settled gallery plan')
    return roster, tasks


def _material(connection, root, roster, task, day, gallery_run, journal, directory):
    metadata, url, profile = task
    saved = range_store.previous(connection, gallery_run, metadata['id'], day)
    if saved is None or saved[1] != digest(canonical([*task, day.isoformat()])):
        raise ValueError('Scheduled SEPLAG handoff lacks its exact gallery checkpoint')
    attempt, _, receipt, payload = saved
    gallery = payload.get('gallery')
    if payload['state'] != 'checked' or payload['gaps'] or gallery is None:
        return receipt, attempt, None
    candidate = profile['gallery']
    if (payload['root'] != metadata or payload['root_url'] != url
            or any(gallery[key] != candidate[key] for key in candidate)):
        raise ValueError('Scheduled SEPLAG handoff differs from its gallery input')
    gallery = verify_gallery_receipt(payload, directory, root=root, roster_checkpoint=roster)
    # Material includes the exact document routes and PDF links, without acquisition timestamps or HTML chrome.
    material = [gallery[key] for key in ('url', 'titles', 'archive_url', 'institution_scope', 'attachments')]
    material.append([(page['url'], page['rows']) for page in gallery['pages']])
    identity = digest(canonical([1, metadata['id'], profile['hosts'], journal, material]))
    return receipt, attempt, identity


def _period(observed_on, identity):
    # Stagger checks of bytes served behind unchanged URLs to avoid rereading the entire archive at once.
    index = observed_on.toordinal()
    distance = (index - int(identity[:8], 16)) % _RECHECK_DAYS
    return date.fromordinal(max(1, index - distance))


def _due(saved, retry):
    return saved is None or retry and saved[0] == 1 and saved[3]['gap'] in _RETRYABLE


def _write_outcome(connection, material, period, day, attempt, root, journal, work, sweep, offset,
                   contexts, seconds, proof, memo):
    report = range_mg_edition_handoff.advance(connection, root, journal, sweep['run_id'], sweep['roster_run_id'], work,
                                              offset=offset, max_galleries=1, seconds=seconds, contexts=contexts)
    if report['next_offset'] == offset:
        return None
    entries, gaps = report['entries'], report['gaps']
    if report['next_offset'] != offset + 1 or len(entries) + len(gaps) != 1:
        raise ValueError('SEPLAG handoff did not settle exactly one gallery')
    payload = {**proof, 'entry': entries[0] if entries else None, 'gap': gaps[0]['reason'] if gaps else None}
    if memo is None and (entries or payload['gap'] in _STRUCTURAL_GAPS):
        return range_store.commit(connection, material, RECEIPT_ROOT, period, 1, material, payload)
    daily = digest(canonical([material, day.isoformat()]))
    return range_store.commit(connection, daily, RECEIPT_ROOT, day, attempt, daily, payload)


def _saved_outcome(connection, material, period, day, through):
    memo = range_store.previous(connection, material, RECEIPT_ROOT, period)
    if memo is not None:
        entry = memo[3]['entry']
        if entry is None or date.fromisoformat(entry['publication_date']) <= through:
            return memo, memo
    # Negative results tied to a publication date or an external response expire at the next observation.
    daily = digest(canonical([material, day.isoformat()]))
    return range_store.previous(connection, daily, RECEIPT_ROOT, day), memo


def _follow(connection, root, journal, window, roster, task, work, sweep, observed_on, offset, retry, contexts,
            seconds):
    try:
        receipt, attempt, material = _material(connection, root, roster, task, window[0], sweep['run_id'],
                                               journal, work / 'bodies')
    except (ValueError, OSError) as error:
        return {'entry': None, 'gap': str(error)[:240]}, False, False
    if material is None:
        return {'entry': None, 'gap': 'mg_edition_gallery_checkpoint_unavailable'}, False, False
    period = _period(observed_on, material)
    saved, _ = _saved_outcome(connection, material, period, observed_on, window[1])
    if not _due(saved, retry):
        return saved[3], saved[0] == 1, False
    lock = digest(canonical([material, period.isoformat()]))
    acquired, = connection.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,723107))', (lock,)).fetchone()
    if not acquired:
        return None, False, False
    try:
        saved, memo = _saved_outcome(connection, material, period, observed_on, window[1])
        needed = _due(saved, retry)
        if needed:
            proof = {'gallery_run': sweep['run_id'], 'roster_run': sweep['roster_run_id'],
                     'gallery_id': task[0]['id'], 'gallery_attempt': attempt, 'gallery_receipt': receipt,
                     'observation_day': observed_on.isoformat()}
            attempt = 2 if saved is not None else 1
            saved = _write_outcome(connection, material, period, observed_on, attempt, root, journal, work, sweep,
                                   offset, contexts, seconds, proof, memo)
        return (saved[3], saved[0] == 1, needed) if saved else (None, False, needed)
    finally:
        connection.execute('SELECT pg_advisory_unlock(hashtextextended(%s,723107))', (lock,))


def _progress(previous, journal, sweep):
    identity = digest(canonical([journal, sweep['roster_run_id'], sweep['run_id'], sweep['task_count']]))
    if previous is None:
        return {'input_identity': identity, 'next_offset': 0, 'retry_offsets': [], 'inspected': 0,
                'linked': 0, 'reused': 0, 'gap_count': 0, 'gaps': []}
    if previous['input_identity'] != identity:
        raise ValueError('The reviewed Diário or settled sweep changed during the SEPLAG handoff')
    return {**previous, 'retry_offsets': previous['retry_offsets'].copy(), 'gaps': previous['gaps'].copy()}


def _record(progress, offset, retry, gallery, outcome, first_attempt, fetched):
    if retry:
        progress['retry_offsets'].pop(0)
    else:
        progress['next_offset'] += 1
        progress['inspected'] += 1
    gap = outcome['gap']
    if gap in _RETRYABLE and first_attempt and not retry:
        progress['retry_offsets'].append(offset)
    elif gap is not None:
        progress['gap_count'] += 1
        if len(progress['gaps']) < 12:
            progress['gaps'].append({'gallery_id': gallery, 'reason': gap})
    else:
        progress['linked'] += 1
    if not fetched and 'gallery_receipt' in outcome and not retry:
        progress['reused'] += 1


def advance(connection, root, window, work, observation, sweep, observed_on, previous, contexts):
    """Read one bounded slice, reusing validated handoff outcomes until their staggered byte check is due."""
    if (not isinstance(work, Path) or type(observed_on) is not date or not isinstance(observation, str)
            or not isinstance(window, tuple) or len(window) != 2 or any(type(day) is not date for day in window)
            or not 1 <= (observed_on - window[0]).days <= 31 or observed_on - window[1] != timedelta(days=1)
            or not isinstance(sweep, dict) or sweep.get('state') not in ('complete', 'partial')
            or previous is not None and not isinstance(previous, dict)):
        raise ValueError('A settled daily SEPLAG gallery sweep is required')
    journal, = date_range.roots_and_profiles(ROOTS, PROFILES, [range_mg_edition_handoff.JOURNAL])
    roster, tasks = _plan(connection, root, window, work, observation, sweep)
    progress = _progress(previous, journal, sweep)
    deadline = time.monotonic() + 95
    downloads = 0
    initial_pass = progress['next_offset'] < len(tasks)
    for _ in range(_MAX_INSPECTED):
        retry = progress['next_offset'] == len(tasks)
        if retry and (initial_pass or not progress['retry_offsets']):
            break
        seconds = int(deadline - time.monotonic())
        if seconds < 1 or downloads >= _MAX_DOWNLOADS:
            break
        offset = progress['retry_offsets'][0] if retry else progress['next_offset']
        task = tasks[offset]
        outcome, first_attempt, fetched = _follow(connection, root, journal, window, roster, task, work, sweep,
                                                  observed_on, offset, retry, contexts, seconds)
        downloads += fetched
        if outcome is None:
            break
        _record(progress, offset, retry, task[0]['id'], outcome, first_attempt, fetched)
    pending = progress['next_offset'] < len(tasks) or bool(progress['retry_offsets'])
    return {**progress, 'state': 'pending' if pending else 'settled'}
