"""Persist one daily observation and its route's next due date in the iaia authority."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.listings.store import boundary


@dataclass(frozen=True)
class Claim:
    """Bind one worker to its schedule, observation day and database lease."""

    key: str
    kind: str
    target: dict
    day: date
    local_day: date
    token: UUID
    previous: dict | None


@dataclass(frozen=True)
class EnrollmentWindow:
    """Spread first checks over a bounded window and daily checks across the local day."""

    start: datetime
    seconds: int

    def __post_init__(self):
        if (not isinstance(self.start, datetime) or self.start.utcoffset() is None
                or type(self.seconds) is not int or not 1 <= self.seconds <= 86400):
            raise ValueError('An aware start and a window of 1–86400 seconds are required')


def enroll(connection, kind, identity, target, first_day, *, window=None, proof=None):
    """Store an explicit schedule once and verify exact repeated enrollment."""
    boundary(connection)
    if kind not in ('range', 'handoff') or type(first_day) is not date or first_day <= date.min:
        raise ValueError('A supported schedule and its first local day are required')
    key = digest(canonical([kind, identity]))
    first_at = None
    if window is not None:
        if not isinstance(window, EnrollmentWindow) or not isinstance(proof, dict) or kind != 'range':
            raise ValueError('Staggered enrollment requires dated publisher evidence')
        first_at = window.start + timedelta(seconds=int(key[8:16], 16) % window.seconds)
        target = {**target, 'daily_offset_seconds': int(key[:8], 16) % 86400}
    with connection.transaction():
        if window is not None:
            from rebuild.listings.source_url_registry import current
            # Share the registry writer's fence across the final proof check and schedule insert.
            connection.execute('SELECT pg_advisory_xact_lock_shared(1313093)')
            if ('diario', target['url'], proof) not in current(connection, target['root']['scope'], as_of=first_day):
                raise ValueError('Publisher qualification changed before enrollment')
        connection.execute('''INSERT INTO public.dentro_iaia_source_recheck_schedule
            (schedule_key,kind,target,first_day,due_day,available_at)
            VALUES (%s,%s,%s,%s,%s,coalesce(%s::timestamptz,%s::timestamp AT TIME ZONE 'America/Sao_Paulo'))
            ON CONFLICT DO NOTHING''', (key, kind, Jsonb(target), first_day, first_day, first_at, first_day))
        actual = connection.execute('''SELECT kind,target,first_day
            FROM public.dentro_iaia_source_recheck_schedule WHERE schedule_key=%s''', (key,)).fetchone()
        stored = actual[1].copy()
        expected = target.copy()
        # Cadence is an insert-only scheduling preference, separate from reader identity.
        stored.pop('daily_offset_seconds', None)
        expected.pop('daily_offset_seconds', None)
        if (actual[0], stored, actual[2]) != (kind, expected, first_day):
            raise ValueError('Existing schedule differs from this enrollment')
    return key


def set_enabled(connection, key, enabled):
    """Pause or resume future claims without replacing any observation."""
    boundary(connection)
    if not isinstance(key, str) or len(key) != 64 or type(enabled) is not bool:
        raise ValueError('Schedule key and explicit enabled state required')
    with connection.transaction():
        changed = connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule SET enabled=%s
            WHERE schedule_key=%s AND (leased_until IS NULL OR leased_until<=clock_timestamp())''',
            (enabled, key)).rowcount
    if not changed:
        raise ValueError('No such schedule or a worker still holds its lease')


def claim(connection):
    """Take the oldest eligible route, skipping locked or still leased work."""
    boundary(connection)
    token = uuid4()
    with connection.transaction():
        row = connection.execute('''WITH candidate AS (
                SELECT schedule_key FROM public.dentro_iaia_source_recheck_schedule
                WHERE enabled AND available_at<=clock_timestamp()
                  AND due_day<=(clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date
                  AND (leased_until IS NULL OR leased_until<=clock_timestamp())
                ORDER BY available_at,schedule_key LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE public.dentro_iaia_source_recheck_schedule AS schedule
            SET lease_token=%s,leased_until=clock_timestamp()+interval '5 minutes'
            FROM candidate WHERE schedule.schedule_key=candidate.schedule_key
            RETURNING schedule.schedule_key,kind,target,due_day,
                (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date''', (token,)).fetchone()
        if row is None:
            return None
        previous = connection.execute('''SELECT result FROM public.dentro_iaia_source_recheck_observation
            WHERE schedule_key=%s AND observation_day=%s AND state='pending' ''', (row[0], row[3])).fetchone()
    return Claim(*row, token, previous[0] if previous else None)


def finish(connection, job, state, result, retry_at):
    """Publish only the live owner's result and advance due date on a final outcome."""
    boundary(connection)
    if (state == 'pending') != isinstance(retry_at, datetime):
        raise ValueError('Only pending observations require an explicit next attempt')
    with connection.transaction():
        updated = connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule
            SET available_at=greatest(clock_timestamp()+interval '1 second',
                coalesce(%s, ((due_day+1)::timestamp AT TIME ZONE 'America/Sao_Paulo')
                    + make_interval(secs => coalesce((target->>'daily_offset_seconds')::int,0)))),
                due_day=due_day+CASE WHEN %s='pending' THEN 0 ELSE 1 END,
                lease_token=NULL,leased_until=NULL
            WHERE schedule_key=%s AND due_day=%s AND lease_token=%s AND leased_until>clock_timestamp()''',
            (retry_at, state, job.key, job.day, job.token)).rowcount
        if not updated:
            return False
        connection.execute('''INSERT INTO public.dentro_iaia_source_recheck_observation
            (schedule_key,observation_day,state,result,target) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (schedule_key,observation_day) DO UPDATE
            SET state=excluded.state,result=excluded.result,recorded_at=excluded.recorded_at,
                target=coalesce(dentro_iaia_source_recheck_observation.target,excluded.target)''',
            (job.key, job.day, state, Jsonb(result), Jsonb(job.target)))
    return True
