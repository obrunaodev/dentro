"""Score independent opening controls against frozen crawler and public observations, offline."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


STAGES = ('route', 'date', 'original', 'qualification', 'linkage', 'signed_delivery', 'public_visibility')
LANES = ('confirmed', 'to_confirm')
OUTCOMES = ('confirmed_before_deadline', 'to_confirm_before_deadline', 'late', 'missed',
            'timing_unknown', 'deadline_pending', 'deadline_unknown')


def _text(row, key):
    if not isinstance(row, dict) or not isinstance(row.get(key), str) or not row[key].strip():
        raise ValueError(f'Expected nonempty {key}')
    return row[key]


def _rows(item, key):
    if not isinstance(item, dict) or not isinstance(item.get(key), list):
        raise ValueError(f'Expected array {key}')
    return item[key]


def _url(row, key):
    value = _text(row, key)
    parts = urlsplit(value)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise ValueError(f'Expected official HTTP(S) URL at {key}')
    return value


def _day(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError('Expected YYYY-MM-DD')
    return parsed


def _instant(value):
    if not isinstance(value, str):
        raise ValueError('Expected timestamp with UTC offset')
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError(f'Missing UTC offset on timestamp {value}')
    return instant


def _identity(row):
    return (_text(row, 'scope'), _text(row, 'issuer'), _text(row, 'edital'),
            _day(_text(row, 'published_on')), _url(row, 'original_url'))


def _bounds(row):
    zone = None
    if 'timezone' in row:
        try:
            zone = ZoneInfo(_text(row, 'timezone'))
        except ZoneInfoNotFoundError as exc:
            raise ValueError('Unknown opening timezone') from exc
    if 'deadline' not in row:
        raise ValueError('Declare deadline null when unverified')
    if row['deadline'] is None:
        return zone, None, None
    value = _text(row, 'deadline')
    if len(value) == 10:
        if zone is None:
            raise ValueError('Date-only deadline requires its official timezone')
        day = _day(value)
        return (zone, datetime.combine(day, time.min, zone),
                datetime.combine(day + timedelta(days=1), time.min, zone))
    instant = _instant(value)
    return zone, instant, instant


def _controls(reference):
    index, controls, owners = {}, {}, {}
    _text(reference, 'method')
    for row in _rows(reference, 'openings'):
        key, identity = _text(row, 'id'), _identity(row)
        _text(row, 'verification')
        bounds = _bounds(row)
        if bounds[1] and bounds[0] and bounds[1].astimezone(bounds[0]).date() < identity[3]:
            raise ValueError('Deadline precedes publication')
        if key in controls:
            raise ValueError('Repeated reference opening; reconcile its independent evidence')
        if 'publisher' in row:
            _url(row, 'publisher')
        controls[key] = row, bounds
        identities = [identity]
        for alias in row.get('aliases', []):
            _text(alias, 'verification')
            alternate = _identity({**row, **alias})
            if (alternate[0], alternate[3]) != (identity[0], identity[3]) or alternate == identity:
                raise ValueError('Alias must preserve scope and original publication day and add an identity')
            identities.append(alternate)
        for item in identities:
            if owners.setdefault(item[:-1], key) != key:
                raise ValueError('Repeated reference opening; reconcile its independent evidence')
            index[item] = key
    return controls, index


def _trace_event(row, route=False):
    stage = _text(row, 'stage')
    if stage not in (STAGES[:2] if route else STAGES) or row.get('status') not in ('passed', 'failed'):
        raise ValueError('Unknown trace stage or status')
    _text(row, 'evidence')
    if 'mode' in row:
        if (row['mode'] not in ('unattended', 'manual', 'replay') or
                (stage, row['status']) != ('signed_delivery', 'passed')):
            raise ValueError('Acquisition mode requires a passed signed delivery')
        for field in ('contest_id', 'signed_receipt', 'lineage_evidence'):
            _text(row, field)
    return _instant(_text(row, 'observed_at'))


def _route_events(observations, controls, as_of, traces):
    for row in observations.get('route_checks', []):
        stamp = _trace_event(row, route=True)
        scope, publisher = _text(row, 'scope'), _text(row, 'publisher')
        start, end = _day(_text(row, 'from')), _day(_text(row, 'through'))
        if end < start:
            raise ValueError('Reversed route check dates')
        if publisher == 'all_configured_roots':
            _text(row, 'completeness_evidence')
        else:
            _url(row, 'publisher')
        for key, (control, _) in controls.items():
            if (stamp <= as_of and control['scope'] == scope and
                    (publisher == 'all_configured_roots' or publisher == control.get('publisher')) and
                    start <= _day(control['published_on']) <= end):
                traces[key].append((stamp, row))


def _observed(observations, index, as_of):
    public, traces, unmatched = defaultdict(list), defaultdict(list), Counter()
    owners = defaultdict(set)
    for row in _rows(observations, 'stages'):
        key, stamp = index.get(_identity(row)), _trace_event(row)
        if stamp <= as_of:
            if key is None:
                unmatched['stages'] += 1
            else:
                traces[key].append((stamp, row))
    for row in _rows(observations, 'public'):
        for field in ('contest_id', 'evidence', 'signed_receipt'):
            _text(row, field)
        if row.get('lane') not in LANES or 'observed_at' not in row:
            raise ValueError('Public observation needs a lane and an observed_at timestamp or null')
        identity = _identity(row)
        key = index.get(identity)
        stamp = None if row['observed_at'] is None else _instant(row['observed_at'])
        if stamp is None or stamp <= as_of:
            if stamp:
                owners[row['contest_id']].add(identity if key is None else key)
            if key is None:
                unmatched['public'] += 1
            else:
                public[key].append((stamp, row))
    conflicts = {i for i, keys in owners.items() if len(keys) > 1}
    return public, traces, unmatched, conflicts


def _history(observations):
    histories = defaultdict(list)
    for row in observations.get('history', []):
        scope = _text(row, 'scope')
        start, end = _instant(_text(row, 'from')), _instant(_text(row, 'through'))
        if end < start:
            raise ValueError('Reversed public history interval')
        histories[scope].append((start, end, _text(row, 'evidence')))
    return histories


def _failure(events, confirmed_times=()):
    # A later downstream success resolves the failure for this opening.
    successes = [(t, STAGES.index(r['stage'])) for t, r in events if r['status'] == 'passed']
    successes.extend((t, STAGES.index('public_visibility')) for t in confirmed_times)
    for i, stage in enumerate(STAGES):
        latest_success = max((t for t, reached in successes if reached >= i), default=None)
        failures = [(t, r) for t, r in events if r['stage'] == stage and r['status'] == 'failed'
                    and (latest_success is None or t > latest_success)]
        if failures:
            stamp, row = min(failures, key=lambda event: event[0])
            return {'stage': stage, 'observed_at': stamp.isoformat(), 'evidence': row['evidence']}
    return None


def _appearance(public, traces, conflicts, lower, publication_start):
    credited = [(t, r) for t, r in public if t and r['contest_id'] not in conflicts]
    if any(r['lane'] == 'confirmed' and t < publication_start for t, r in credited):
        raise ValueError('Confirmed observation requires evidence of prior publication in the official timezone')
    timely = [(t, r) for t, r in credited if lower and t < lower]
    deliveries = [(t, r) for t, r in traces if 'mode' in r]
    modes_by_receipt = {}
    for _, row in deliveries:
        key = row['contest_id'], row['signed_receipt']
        if modes_by_receipt.setdefault(key, row['mode']) != row['mode']:
            raise ValueError('Conflicting provenance for the same signed delivery')
    linked = [(pt, d) for pt, p in credited if p['lane'] == 'confirmed'
              for dt, d in deliveries if publication_start <= dt <= pt and
              (d['contest_id'], d['signed_receipt']) == (p['contest_id'], p['signed_receipt'])]
    lineage = {(d['mode'], d['lineage_evidence']) for pt, d in linked if lower and pt < lower}
    automatic = [pt for pt, d in linked if d['mode'] == 'unattended']
    by_snapshot = defaultdict(set)
    for stamp, row in credited:
        by_snapshot[stamp].add(row['contest_id'])
    duplicates = {i for ids in by_snapshot.values() if len(ids) > 1 for i in ids}
    return credited, {r['lane'] for _, r in timely}, sorted(lineage), sorted(duplicates), automatic


def _outcome(lanes, credited, bounds, as_of, history):
    _, lower, upper = bounds
    if not upper:
        return 'deadline_unknown'
    for lane in LANES:
        if lane in lanes:
            return lane + '_before_deadline'
    if as_of < upper:
        return 'deadline_pending'
    if history and not any(lower <= t < upper for t, _ in credited):
        return 'late' if any(t >= upper for t, _ in credited) else 'missed'
    return 'timing_unknown'


def _stage_diagnosis(traces, credited, automatic, start, conflicts):
    confirmed = [t for t, r in credited if r['lane'] == 'confirmed']
    valid = [(t, r) for t, r in traces if r['stage'] != 'signed_delivery' or
             r['status'] == 'failed' or (t >= start and r.get('contest_id') not in conflicts)]
    failure = _failure(valid, confirmed)
    # A signed manual recovery can resolve a public gap while the crawler's route still fails.
    blind = [(t, r) for t, r in valid if r['status'] == 'failed'
             or STAGES.index(r['stage']) < STAGES.index('signed_delivery') or r.get('mode') == 'unattended']
    diagnosis = 'unknown'
    if failure:
        diagnosis = 'evidenced_failure'
    elif confirmed:
        diagnosis = 'publicly_confirmed'
    return {'stage_diagnosis': diagnosis, 'first_evidenced_failure_as_of': failure,
            'first_blind_failure_as_of': _failure(blind, automatic)}


def _case(control, bounds, public, traces, histories, as_of, conflicts):
    zone, lower, upper = bounds
    published = _day(control['published_on'])
    # UTC-12 is the last civil zone to enter the official day. Near midnight the
    # source timezone is necessary to establish which side of publication we saw.
    start = datetime.combine(published, time.min, zone or timezone(timedelta(hours=-12)))
    credited, lanes, lineage, duplicates, automatic = _appearance(public, traces, conflicts, lower, start)
    modes = sorted({m for m, _ in lineage})
    history = []
    if zone and upper and upper <= as_of:
        history = [e for lo, hi, e in histories if lo <= start and hi >= upper]
    # A public ID assigned to different controls makes its appearance ambiguous.
    conflicted = sorted({r['contest_id'] for t, r in public if t and r['contest_id'] in conflicts})
    untimed = sum(t is None for t, _ in public)
    outcome = _outcome(lanes, credited, bounds, as_of, history and not conflicted and not untimed)
    same_day = sorted({r['lane'] for t, r in credited if zone and t.astimezone(zone).date() == published})
    return {'id': control['id'], 'published_on': control['published_on'], 'deadline': control['deadline'],
            'deadline_elapsed': upper is not None and upper <= as_of, 'outcome': outcome,
            'confirmed_before_deadline': 'confirmed' in lanes, 'to_confirm_before_deadline': 'to_confirm' in lanes,
            'confirmed_unattended_before_deadline': 'unattended' in modes, 'timely_confirmed_modes': modes,
            'lineage_evidence': [e for _, e in lineage],
            'seen_on_publication_day': same_day if zone else None,
            'first_observed_by_lane': {lane: min(t for t, r in credited if r['lane'] == lane).isoformat()
                                       for lane in LANES if any(r['lane'] == lane for _, r in credited)},
            'untimed_public_rows': untimed, 'duplicate_public_ids': duplicates,
            'conflicting_public_ids': conflicted, 'deadline_history_evidence': history,
            **_stage_diagnosis(traces, credited, automatic, start, conflicts),
            'public_evidence': sorted({r['evidence'] for _, r in credited}),
            'signed_receipts': sorted({r['signed_receipt'] for _, r in credited})}


def score(reference, observations, as_of):
    """Evaluate verified openings as of an offset-aware cutoff without invoking acquisition."""
    cutoff = _instant(as_of)
    controls, index = _controls(reference)
    blind_run = _text(observations, 'blind_run')
    public, traces, unmatched, conflicts = _observed(observations, index, cutoff)
    _route_events(observations, controls, cutoff, traces)
    histories = _history(observations)
    future = {key for key, (row, (zone, _, _)) in controls.items()
              if _day(row['published_on']) > cutoff.astimezone(zone or cutoff.tzinfo).date()}
    cases = [_case(row, bounds, public[key], traces[key], histories[row['scope']], cutoff, conflicts)
             for key, (row, bounds) in controls.items() if key not in future]
    mature = [case for case in cases if case['deadline_elapsed']]
    counts = Counter(case['outcome'] for case in cases)
    return {'as_of': as_of, 'method': reference['method'], 'blind_run': blind_run,
            'verified_openings': len(cases), 'not_yet_published': sorted(future),
            'outcomes': {s: counts[s] for s in OUTCOMES},
            'matured_deadlines': {'denominator': len(mature), 'confirmed_before_deadline': sum(
                c['confirmed_before_deadline'] for c in mature), 'confirmed_unattended_before_deadline': sum(
                c['confirmed_unattended_before_deadline'] for c in mature), 'to_confirm_before_deadline': sum(
                c['to_confirm_before_deadline'] for c in mature)},
            'openings_with_duplicate_public_ids': sum(bool(c['duplicate_public_ids']) for c in cases),
            'unmatched_observations': dict(unmatched), 'cases': cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('reference', 'observations'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--as-of', required=True)
    args = parser.parse_args()
    raw = {k: getattr(args, k).read_bytes() for k in ('reference', 'observations')}
    result = score(json.loads(raw['reference']), json.loads(raw['observations']), args.as_of)
    result['input_sha256'] = {k: sha256(v).hexdigest() for k, v in raw.items()}
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
