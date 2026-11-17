"""Reduce current, cited lifecycle events for one exact offering."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from .act_assembly import SHA256


_UTC = timezone.utc
_ACTIONS = frozenset({
    'authorized', 'opening', 'deadline_change', 'deadline_gap', 'registration_confirmation',
    'suspended', 'cancelled', 'final', 'reopened', 'stage_gap',
})
_OPERATIVE = frozenset({'suspended', 'cancelled', 'final', 'reopened', 'stage_gap'})
_TERMINAL = frozenset({'cancelled', 'final'})
_CHANGES_REGISTRATION = frozenset({'opening', 'deadline_change', 'deadline_gap', 'reopened'})
_MAX_EVENTS = 256


def _instant(value):
    if type(value) is not datetime or value.utcoffset() is None:
        raise ValueError('An aware datetime is required')
    return value.astimezone(_UTC)


def _start_of_day(day, zone):
    midnight = datetime.combine(day, time.min)
    candidates = {midnight.replace(tzinfo=zone, fold=fold).astimezone(_UTC) for fold in (0, 1)}
    # A DST change at midnight can put one candidate on the preceding day.
    possible = [instant for instant in candidates if instant.astimezone(zone).date() >= day]
    if not possible:
        raise ValueError('No local day boundary')
    return min(possible)


@dataclass(frozen=True)
class TimeEvidence:
    """Documented instant or inclusive interval of possible instants in an official zone."""

    earliest: datetime
    latest: datetime
    zone: str
    wording: str

    def __post_init__(self):
        if (not isinstance(self.zone, str) or not 1 <= len(self.zone) <= 96
                or not isinstance(self.wording, str) or not 1 <= len(self.wording) <= 256
                or not self.wording.isprintable()):
            raise ValueError('Official wording and time zone are required')
        ZoneInfo(self.zone)
        object.__setattr__(self, 'earliest', _instant(self.earliest))
        object.__setattr__(self, 'latest', _instant(self.latest))
        if self.latest < self.earliest:
            raise ValueError('Reversed interval')

    @classmethod
    def local_day(cls, day, zone, wording):
        """Represent a date-only publication or cutoff without inventing an hour."""
        if type(day) is not date or day in (date.min, date.max):
            raise ValueError('A representable official date is required')
        local = ZoneInfo(zone)
        first, after = _start_of_day(day, local), _start_of_day(day + timedelta(days=1), local)
        if first >= after:
            raise ValueError('No such date in the official zone')
        return cls(first, after - timedelta(microseconds=1), zone, wording)

    def relation(self, instant):
        """Classify an instant against an exclusive cutoff of uncertain precision."""
        instant = _instant(instant)
        if instant < self.earliest:
            return 'before'
        return 'after' if instant >= self.latest else 'uncertain'


@dataclass(frozen=True)
class Registration:
    """Verified first opening and first prohibited enrollment instant(s)."""

    opens: TimeEvidence
    closes: TimeEvidence

    def __post_init__(self):
        if (type(self.opens) is not TimeEvidence or type(self.closes) is not TimeEvidence
                or self.opens.earliest >= self.closes.latest):
            raise ValueError('Registration interval could not have opened before it closed')


@dataclass(frozen=True)
class OfferingEvent:
    """One current official act or material evidence gap for a named offering."""

    offering_id: UUID
    act_id: UUID
    scope_proof_id: str
    kind: str
    published: TimeEvidence
    registration: Registration | None = None
    first_observed_at: datetime | None = None

    def __post_init__(self):
        if (not _uuid(self.offering_id) or not _uuid(self.act_id)
                or not isinstance(self.scope_proof_id, str) or not SHA256.fullmatch(self.scope_proof_id)
                or not isinstance(self.kind, str) or self.kind not in _ACTIONS
                or type(self.published) is not TimeEvidence):
            raise ValueError('A scoped event with exact act and evidence identifiers is required')
        if self.registration is not None and (type(self.registration) is not Registration
                or self.kind not in {'opening', 'deadline_change', 'reopened'}):
            raise ValueError('Registration does not belong to this type of event')
        if self.kind == 'deadline_change' and self.registration is None:
            raise ValueError('An unreadable changed deadline requires an explicit gap')
        if self.first_observed_at is not None:
            found = _instant(self.first_observed_at)
            if found < self.published.earliest:
                raise ValueError('Official receipt precedes possible publication')
            object.__setattr__(self, 'first_observed_at', found)


@dataclass(frozen=True)
class Lifecycle:
    """Bounded current status, registration authority and cited decision inputs."""

    status: str
    eligible: bool
    retired: bool
    registration: Registration | None
    final_publication: TimeEvidence | None
    stage_evidence: tuple[OfferingEvent, ...]
    registration_evidence: tuple[OfferingEvent, ...]


def _uuid(value):
    return type(value) is UUID and value.version == 4


def _known_at(event):
    if event.first_observed_at is None:
        return event.published.latest
    return min(event.published.latest, event.first_observed_at)


def _receipt_bounds(events):
    bounds = {}
    for event in events:
        upper = _known_at(event)
        bounds[event.act_id] = min(bounds.get(event.act_id, upper), upper)
    return bounds


def _latest_possible(events):
    if not events:
        return ()
    latest_earliest = max(event.published.earliest for event in events)
    bounds = _receipt_bounds(events)
    return tuple(sorted((event for event in events if bounds[event.act_id] >= latest_earliest),
                        key=lambda event: (event.act_id, event.scope_proof_id)))


def _stage(events):
    operational = [event for event in events if event.kind in _OPERATIVE]
    openings = [event for event in events if event.kind == 'opening']
    boundaries = _latest_possible([event for event in operational if event.kind in _TERMINAL | {'reopened'}])
    retired = any(event.kind in _TERMINAL for event in boundaries)
    # An opening/edit notice cannot revive a previously suspended, cancelled or final offering.
    if retired:
        possible = _latest_possible([*boundaries, *(event for event in operational if event.kind == 'stage_gap')])
    else:
        possible = _latest_possible(operational or openings or [event for event in events if event.kind == 'authorized'])
    kinds = {event.kind for event in possible}
    if len(kinds) != 1 or 'stage_gap' in kinds:
        return 'verification_pending', retired, possible
    return possible[0].kind, retired, possible


def _window_key(window):
    return window.earliest, window.latest


def _registration_key(registration):
    return (_window_key(registration.opens), _window_key(registration.closes)) if registration else None


def _registration(events):
    possible = _latest_possible([event for event in events if event.kind in _CHANGES_REGISTRATION])
    keys = {_registration_key(item.registration) for item in possible}
    if len(keys) == 1 and None not in keys:
        return possible[0].registration, possible, False
    gap = len(keys) > 1 or any(item.kind in ('deadline_gap', 'reopened') for item in possible)
    return None, possible, gap


def _first_final(events):
    reopened = _latest_possible([event for event in events if event.kind == 'reopened'])
    bounds = _receipt_bounds(events)
    floor = max((bounds[event.act_id] for event in reopened), default=None)
    finals = [event for event in events if event.kind == 'final'
              and (floor is None or bounds[event.act_id] >= floor)]
    earliest_latest = min(bounds[event.act_id] for event in finals)
    possible = tuple(event for event in finals if event.published.earliest <= earliest_latest)
    consistent = len({(event.published.earliest, bounds[event.act_id]) for event in possible}) == 1
    separated = floor is None or all(event.published.earliest > floor for event in possible)
    if consistent and separated:
        cited = possible[0].published
        return TimeEvidence(cited.earliest, earliest_latest, cited.zone, cited.wording), possible
    return None, possible


def _stage_at(stage, registration, gap, now):
    if stage in ('suspended', 'cancelled', 'verification_pending'):
        return stage, False
    if gap:
        return 'verification_pending', False
    if registration is None:
        return ('authorized', True) if stage == 'authorized' else ('edital_published', False)
    cutoff = registration.closes.relation(now)
    if cutoff == 'after':
        return 'registration_closed', False
    if cutoff == 'uncertain':
        return 'verification_pending', False
    opened = registration.opens.relation(now) == 'after'
    return ('registration_open' if opened else 'edital_published'), True


def _current_events(offering_id, events, now):
    by_act, by_proof = {}, {}
    for event in events:
        if event.offering_id != offering_id or event.published.earliest > now:
            continue
        semantic = (event.kind, _window_key(event.published), _registration_key(event.registration))
        proof = event.act_id, event.scope_proof_id
        if by_act.setdefault(event.act_id, semantic) != semantic or by_proof.setdefault(proof, event) != event:
            raise ValueError('Conflicting inputs for one act and offering')
    return tuple(by_proof[key] for key in sorted(by_proof))


def _decide(events, now):
    stage, retired, stage_source = _stage(events)
    registration, registration_source, gap = _registration(events)
    if stage == 'final':
        final, final_source = _first_final(events)
        sources = tuple(dict.fromkeys((*stage_source, *final_source)))
        return Lifecycle('finalized', False, True, registration, final, sources, registration_source)
    status, eligible = _stage_at(stage, registration, gap, now)
    return Lifecycle(status, eligible, retired, registration, None, stage_source, registration_source)


def _meaning(result):
    return (result.status, result.eligible, result.retired, _registration_key(result.registration),
            _window_key(result.final_publication) if result.final_publication else None)


def decide_lifecycle(offering_id, events, as_of):
    """Recompute from current scoped evidence without using collection order or sibling acts."""
    if (not _uuid(offering_id) or type(events) is not tuple or len(events) > _MAX_EVENTS
            or any(type(event) is not OfferingEvent for event in events)):
        raise ValueError('A bounded set of typed offering events is required')
    now = _instant(as_of)
    possible = _current_events(offering_id, events, now)
    known = tuple(event for event in possible if _known_at(event) <= now)
    current = _decide(known, now)
    if possible == known:
        return current
    alternative = _decide(possible, now)
    if _meaning(current) == _meaning(alternative):
        return current
    # Pending publication cannot retire an offering or admit a new workspace.
    preserve_registration = _registration_key(current.registration) == _registration_key(alternative.registration)
    return Lifecycle('verification_pending', False, current.retired,
                     current.registration if preserve_registration else None, current.final_publication,
                     tuple(dict.fromkeys((*current.stage_evidence, *alternative.stage_evidence))),
                     tuple(dict.fromkeys((*current.registration_evidence, *alternative.registration_evidence))))
