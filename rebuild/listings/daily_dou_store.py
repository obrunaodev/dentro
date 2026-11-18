"""Carry settled iaia DOU discovery into an independently leased intake ledger."""
from collections import Counter
from datetime import date, timedelta
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings.date_range import _export_attempt, run_identity
from rebuild.listings.range_dou_pages import PUBLICATION_ID, _locator
from rebuild.listings.range_store import previous
from rebuild.listings.store import boundary

MAX_ATTEMPTS = 5


def supported_listing(row):
    """Select regular Section 3 recruitment leads for acquisition only."""
    if (not isinstance(row, dict) or not isinstance(row.get('publication_id'), str)
            or not PUBLICATION_ID.fullmatch(row['publication_id'])
            or not normalized(row.get('title', '')).startswith('edital ')
            or normalized(row.get('publication_type', '')) != 'edital de concurso publico'
            or len(canonical(row)) > 32000):
        return False
    try:
        _locator(row)
    except (KeyError, TypeError, ValueError):
        return False
    return True


def selected_checkpoint(connection, run, root, day):
    """Keep the selected positive receipt when a bounded retry failed to replace it."""
    latest = previous(connection, run, root, day)
    if latest is None:
        raise ValueError('Settled DOU observation lacks its publication checkpoint')
    selected, _ = _export_attempt(connection, run, root, day, latest)
    return selected


def _settled_candidates(connection, observation_day, target, result, outcome):
    root, url, profile, lookback = (target[key] for key in ('root', 'url', 'profile', 'lookback'))
    first = date.fromordinal(max(date.min.toordinal(), observation_day.toordinal() - lookback))
    window = first, observation_day - timedelta(days=1)
    run = run_identity([(root, url, profile)], window, 'daily-' + observation_day.isoformat())
    if result['run_id'] != run or result['root_id'] != root['id'] or result['retries_pending'] != 0:
        raise ValueError('Settled DOU observation differs from its scheduled plan')
    dates = [day.isoformat() for day in window]
    states, candidates, withheld = Counter(), [], set()
    for offset in range((window[1] - window[0]).days + 1):
        day = first + timedelta(days=offset)
        attempt, input_digest, receipt, payload = selected_checkpoint(connection, run, root['id'], day)
        if (input_digest != digest(canonical([root, url, profile, day.isoformat()]))
                or (payload['root'], payload['root_url'], payload['window'], payload['day'], payload['adapter'])
                != (root, url, dates, day.isoformat(), 'dou')):
            raise ValueError('DOU checkpoint differs from the exact scheduled input')
        states[payload['state']] += 1
        ambiguous = {gap['publication_id'] for gap in payload['gaps'] if 'publication_id' in gap}
        withheld.update(ambiguous)
        for row in payload['publications']:
            if row['date'] == day.isoformat() and supported_listing(row):
                candidates.append((day, root['id'], run, attempt, receipt, row))
            else:
                withheld.add(row['publication_id'])
    expected = 'incomplete' if states['partial'] or states['blocked'] else 'complete'
    if dict(states) != result['states'] or sum(states.values()) != result['task_count'] or outcome != expected:
        raise ValueError('Settled DOU observation differs from its committed checkpoint totals')
    return candidates, sorted(withheld)


def discover(connection):
    """Read one settled source schedule observation and atomically retain its new DOU leads."""
    boundary(connection)
    row = connection.execute('''SELECT o.schedule_key,o.observation_day,coalesce(o.target,s.target),o.result,o.state
        FROM public.dentro_iaia_source_recheck_observation o
        JOIN public.dentro_iaia_source_recheck_schedule s USING (schedule_key)
        WHERE s.kind='range' AND coalesce(o.target,s.target)#>>'{profile,adapter}'='dou'
          AND o.state IN ('complete','incomplete') AND NOT EXISTS (
            SELECT 1 FROM public.dentro_iaia_daily_dou_read r
            WHERE r.schedule_key=o.schedule_key AND r.observation_day=o.observation_day)
        ORDER BY o.recorded_at,o.schedule_key,o.observation_day LIMIT 1''').fetchone()
    if row is None:
        return None
    schedule, observed, target, result, outcome = row
    candidates, withheld = _settled_candidates(connection, observed, target, result, outcome)
    with connection.transaction():
        inserted = connection.execute('''INSERT INTO public.dentro_iaia_daily_dou_read
            (schedule_key,observation_day) VALUES (%s,%s) ON CONFLICT DO NOTHING''',
            (schedule, observed)).rowcount
        if not inserted:
            return None
        for day, root, run, attempt, receipt, publication in candidates:
            # Different daily windows and reader URLs can observe the same official publication.
            connection.execute('''INSERT INTO public.dentro_iaia_daily_dou_intake AS i
                (publication_id,publication_day,schedule_key,observation_day,root_id,run_id,
                 checkpoint_attempt,checkpoint_sha256,publication)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (publication_id) DO UPDATE SET conflict_at=clock_timestamp()
                WHERE i.conflict_at IS NULL AND (i.publication - 'excerpt' - 'listing_url') <>
                    (excluded.publication - 'excerpt' - 'listing_url')''',
                (publication['publication_id'], day, schedule, observed, root, run, attempt, receipt, Jsonb(publication)))
        if withheld:
            connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake SET conflict_at=clock_timestamp()
                WHERE conflict_at IS NULL AND publication_id=ANY(%s)''', (withheld,))
    return {'schedule_key': schedule, 'observation_day': observed.isoformat(), 'listings': len(candidates)}


def claim(connection):
    """Lease one due capture or qualification without holding a lock across I/O."""
    boundary(connection)
    token = uuid4()
    with connection.transaction():
        row = connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake i
            SET lease=%s,leased_until=clock_timestamp()+interval '5 minutes'
            WHERE i.publication_id=(
                SELECT publication_id FROM public.dentro_iaia_daily_dou_intake
                WHERE state IN ('discovered','approved') AND next_attempt<=clock_timestamp()
                  AND (leased_until IS NULL OR leased_until<=clock_timestamp()) AND conflict_at IS NULL
                ORDER BY next_attempt,publication_id FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING publication_id,state,publication_day,root_id,run_id,checkpoint_attempt,checkpoint_sha256,
                      publication,document_digest,attachment,approval''', (token,)).fetchone()
    if row is None:
        return None
    names = ('publication_id','state','day','root','run_id','attempt','checkpoint_sha256',
             'publication','checksum','attachment','approval')
    return dict(zip(names, row), token=token)


def checkpoint(connection, job):
    """Recheck that work still carries the selected daily checkpoint and exact listing row."""
    attempt, _, receipt, payload = selected_checkpoint(connection, job['run_id'], job['root'], job['day'])
    prior = job['publication']
    if ((attempt, receipt) != (job['attempt'], job['checkpoint_sha256'])
            or [row for row in payload['publications'] if row['publication_id'] == job['publication_id']] != [prior]):
        raise ValueError('Daily intake source checkpoint changed')
    return payload


def approve(connection, publication_id, checksum, approval):
    """Commit approval once against the exact captured bytes already validated by the caller."""
    boundary(connection)
    with connection.transaction():
        row = connection.execute('''SELECT state,approval FROM public.dentro_iaia_daily_dou_intake
            WHERE publication_id=%s AND document_digest=%s AND conflict_at IS NULL
              AND state IN ('captured','approved','qualified') FOR UPDATE''', (publication_id, checksum)).fetchone()
        if row is None:
            raise ValueError('Captured DOU candidate changed during approval')
        if row[1] is not None:
            if row[1] != approval:
                raise ValueError('Existing exact policy approval differs')
            return row[0]
        connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake
            SET approval=%s,state='approved',attempts=0,next_attempt=clock_timestamp()
            WHERE publication_id=%s''', (Jsonb(approval), publication_id))
    return 'approved'


def current_lease(connection, job):
    """Lock only an unexpired, unambiguous intake job for its next authority write."""
    return connection.execute('''SELECT attempts FROM public.dentro_iaia_daily_dou_intake
        WHERE publication_id=%s AND state=%s AND lease=%s AND leased_until>clock_timestamp()
          AND conflict_at IS NULL FOR UPDATE''', (job['publication_id'], job['state'], job['token'])).fetchone()


def finish(connection, job, *, attachment=None, qualified=None, error=None):
    """Commit a result once while its unexpired lease and exact occurrence remain current."""
    boundary(connection)
    if (sum(value is not None for value in (attachment, qualified, error)) != 1
            or (attachment is not None and job['state'] != 'discovered')
            or (qualified is not None and job['state'] != 'approved')):
        raise ValueError('One outcome matching the leased intake stage is required')
    with connection.transaction():
        current = current_lease(connection, job)
        if current is None:
            return 'lease_lost'
        if error is not None:
            attempts = current[0] + 1
            state = 'held' if attempts == MAX_ATTEMPTS else job['state']
            connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake SET state=%s,attempts=%s,last_error=%s,
                next_attempt=clock_timestamp()+interval '2 minutes',lease=NULL,leased_until=NULL WHERE publication_id=%s''',
                (state, attempts, error, job['publication_id']))
        elif attachment is not None:
            state = 'captured'
            checksum = attachment['receipt']['sha256']
            connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake SET state=%s,attachment=%s,document_digest=%s,
                last_error=NULL,lease=NULL,leased_until=NULL WHERE publication_id=%s''',
                (state, Jsonb(attachment), checksum, job['publication_id']))
        else:
            state = 'qualified'
            connection.execute('''UPDATE public.dentro_iaia_daily_dou_intake SET state=%s,native_run_id=%s,origin_id=%s,
                qualified_at=clock_timestamp(),last_error=NULL,lease=NULL,leased_until=NULL WHERE publication_id=%s''',
                (state, qualified.run_id, qualified.origin_id, job['publication_id']))
    return state
