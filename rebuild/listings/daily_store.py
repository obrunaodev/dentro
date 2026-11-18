"""Persist one daily observation and its route's next due date in the iaia authority."""
from dataclasses import dataclass
from datetime import date, datetime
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


def enroll(connection, kind, identity, target, first_day):
    """Store an explicit schedule once and verify exact repeated enrollment."""
    boundary(connection)
    if kind not in ('range', 'handoff') or type(first_day) is not date or first_day <= date.min:
        raise ValueError('A supported schedule and its first local day are required')
    key = digest(canonical([kind, identity]))
    with connection.transaction():
        connection.execute('''INSERT INTO public.dentro_iaia_source_recheck_schedule
            (schedule_key,kind,target,first_day,due_day,available_at)
            VALUES (%s,%s,%s,%s,%s,%s::timestamp AT TIME ZONE 'America/Sao_Paulo')
            ON CONFLICT DO NOTHING''', (key, kind, Jsonb(target), first_day, first_day, first_day))
        actual = connection.execute('''SELECT kind,target,first_day
            FROM public.dentro_iaia_source_recheck_schedule WHERE schedule_key=%s''', (key,)).fetchone()
        if actual != (kind, target, first_day):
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
                coalesce(%s, (due_day+1)::timestamp AT TIME ZONE 'America/Sao_Paulo')),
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
