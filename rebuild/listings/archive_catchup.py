"""Catch up a bounded family of enrolled archives without changing their daily schedule."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import argparse
import json
import re
import shutil
import time
from zoneinfo import ZoneInfo
from psycopg import OperationalError
from psycopg.types.json import Jsonb

from rebuild.core.encoding import canonical, digest
from rebuild.transport.http import MIB, SourceFailure
from rebuild.listings.range_http import OfficialFetch
from rebuild.institutions.sync import connect
from rebuild.listings.scheduled_backfill import backfill

TABLE = 'public.dentro_iaia_archive_catchup'
LOCK = (1313096, 4)
DAY_BYTES = 48 * MIB
ZONE = ZoneInfo('America/Sao_Paulo')


class PublisherDeferred(Exception):
    """Return capacity to the daily scheduler without recording an incomplete source observation."""


@dataclass(frozen=True)
class Window:
    """Limit a campaign to an exact publisher protocol, jurisdiction family and closed dates."""
    protocol: str
    family: str
    start: date
    end: date

    def __post_init__(self):
        if (not isinstance(self.protocol, str) or not isinstance(self.family, str)
                or not re.fullmatch(r'[a-z][a-z0-9-]{2,63}',self.protocol) or not re.fullmatch(
                r'municipal:(?:executive|legislative):[1-9][0-9]',self.family)
                or type(self.start) is not date or type(self.end) is not date
                or not 0 <= (self.end-self.start).days <= 30):
            raise ValueError('Choose one enrolled municipal publisher family and up to 31 explicit days')


def _routes(db, window, today, *, preflight=False):
    # Compare the exact source identity. Changes to schedule timings do not invalidate historical proofs.
    # Each complete manifest can contradict a former terminal result for the same route.
    revision = 's.rev' if preflight else "CASE WHEN w.state='complete' THEN w.evidence_sha256 ELSE s.rev END"
    priority = "CASE WHEN s.window_state='ready' THEN 0 ELSE 1 END," if preflight else ""
    if preflight:
        where = """WHERE s.window_state IS NULL OR s.window_state='ready' OR (s.window_state='held'
            AND s.window_attempt<2 AND s.window_started<=clock_timestamp()-interval '6 hours')"""
        selection = ()
    else:
        # Recent inconclusive dates must not use up all eight candidate slots.
        where = f"""WHERE EXISTS (SELECT 1 FROM generate_series(0,%s) d(offset_day)
            WHERE NOT EXISTS (SELECT 1 FROM {TABLE} h
                WHERE (h.schedule_key,h.revision,h.publication_day)=(s.schedule_key,s.rev,%s::date+d.offset_day)
                AND (h.terminal OR h.started_at>clock_timestamp()-interval '6 hours')))"""
        selection = ((window.end-window.start).days,window.start)
    return db.execute(f'''WITH eligible AS (
        SELECT schedule_key,target,encode(sha256(convert_to(jsonb_build_array(target->'root',target->'url',
            target->'profile')::text,'UTF8')),'hex') rev
        FROM public.dentro_iaia_source_recheck_schedule s WHERE enabled AND kind='range' AND first_day<=%s
        AND target#>>'{{profile,protocol}}'=%s AND target#>>'{{root,scope}}' LIKE %s
        AND EXISTS (SELECT 1 FROM (SELECT DISTINCT ON (route_key) url,observed_on
            FROM public.dentro_iaia_official_source_history WHERE scope=s.target#>>'{{root,scope}}' AND kind='diario'
            ORDER BY route_key,observed_on DESC,recorded_at DESC,evidence_sha256 DESC) h
            WHERE h.url=s.target->>'url' AND h.observed_on BETWEEN %s::date-30 AND %s)
        AND (lease_token IS NULL OR leased_until<=clock_timestamp())
        AND %s::date < %s::date-(target->>'lookback')::int), observed AS (
        SELECT s.schedule_key,s.target,{revision} rev,w.state window_state,w.attempt window_attempt,w.started_at window_started
        FROM eligible s LEFT JOIN LATERAL (SELECT state,attempt,evidence_sha256,started_at FROM public.dentro_iaia_archive_window
            WHERE (schedule_key,revision,first_day,last_day)=(s.schedule_key,s.rev,%s,%s) ORDER BY attempt DESC LIMIT 1) w ON true)
        SELECT s.schedule_key,s.target,s.rev FROM observed s LEFT JOIN {TABLE} a
        ON a.schedule_key=s.schedule_key AND a.revision=s.rev AND a.publication_day BETWEEN %s AND %s
        {where} GROUP BY s.schedule_key,s.target,s.rev,s.window_state
        ORDER BY {priority}max(a.started_at) NULLS FIRST,s.schedule_key LIMIT 8''',(today,window.protocol,window.family+':%',today,today,
        window.end,today,window.start,window.end,window.start,window.end,*selection)).fetchall()


def outcome(payload, protocol):
    """Separate official empty dates from dates that failed or provided no dated receipt."""
    state=payload['state']
    if state in ('partial','blocked'):
        return state
    if payload.get('original_documents') or payload.get('editions') or payload.get('publications'):
        return 'checked'
    for coverage in payload.get('archive_coverage',()):
        if coverage.get('date')!=payload['day']:
            continue
        if coverage.get('status')=='verified_no_edition' and coverage.get('sha256'):
            return 'no_edition'
        # CIGA emits a dated complete listing only after checking the official entity and its no-results message.
        if (protocol=='ciga-entity-daily' and state=='checked' and 'original_documents' in payload
                and coverage.get('next_url') is None
                and any(p.get('sha256') for p in coverage.get('pages',()))):
            return 'no_publications'
    return 'empty_unconfirmed'


def _histories(db, key, revision, window):
    rows=db.execute(f'''SELECT DISTINCT ON (publication_day) publication_day,attempt,terminal,
        started_at FROM {TABLE} WHERE schedule_key=%s AND revision=%s AND publication_day BETWEEN %s AND %s
        ORDER BY publication_day,attempt DESC''',(key,revision,window.start,window.end))
    return {day:(attempt,terminal,started) for day,attempt,terminal,started in rows}


def _current(db,target,today):
    from rebuild.listings.source_url_registry import current
    return any(kind=='diario' and url==target['url'] for kind,url,_ in current(db,target['root']['scope'],as_of=today))


def _manifest_days(db, work, row, window):
    key,target,revision=row
    complete=db.execute("""SELECT 1 FROM public.dentro_iaia_archive_window WHERE schedule_key=%s AND evidence_sha256=%s
        AND first_day=%s AND last_day=%s AND state='complete'""",(key,revision,window.start,window.end)).fetchone()
    if not complete:
        return {}
    raw=(work/'bodies'/revision).read_bytes()
    if digest(raw)!=revision:
        raise ValueError('Issuer window evidence hash changed')
    proof=json.loads(raw)
    if (proof['root'],proof['issuer'],proof['start'],proof['end'])!=(target['url'],target['profile']['entity_label'],str(window.start),str(window.end)):
        raise ValueError('Issuer window source identity changed')
    days={}
    for url,stamp in proof['acts'].items():
        days.setdefault(stamp,[]).append(url)
    return days


def _choose_day(db, window, row, now, *, manifest_days=None):
    key,target,revision=row
    history=_histories(db,key,revision,window)
    for offset in range((window.end-window.start).days+1):
        day=window.end-timedelta(days=offset)
        last=history.get(day)
        if last and (last[1] or last[2]+timedelta(hours=6)>now):
            continue
        root,url,profile=(target[k] for k in ('root','url','profile'))
        checksum=digest(canonical([root,url,profile,day.isoformat()]))
        required=manifest_days.get(str(day),()) if manifest_days else ()
        filter_sql = ""
        args = (root['id'],day,checksum)
        if required:
            filter_sql = """AND (payload->>'issuer_window_sha256'=%s OR (payload->>'state'='checked'
                AND payload->'original_documents' @> %s))"""
            args += (revision,Jsonb([{'url':url} for url in required]))
        saved=db.execute(f'''SELECT run_id,receipt_digest,payload,attempt,count(*) OVER () FROM public.dentro_iaia_date_range_checkpoint
            WHERE root_id=%s AND publication_day=%s AND input_digest=%s AND NOT (payload ? 'ciga_parent_search') {filter_sql}
            ORDER BY (payload->>'state'='checked') DESC,recorded_at DESC LIMIT 1''',args).fetchone()
        if saved:
            result=outcome(saved[2],window.protocol)
            verified=result in ('checked','no_edition','no_publications')
            exhausted=saved[3]>=2 or saved[4]>=2
            if last is None:
                db.execute(f'''INSERT INTO {TABLE} (schedule_key,revision,publication_day,attempt,outcome,
                    terminal,run_id,receipt_digest) VALUES (%s,%s,%s,0,%s,%s,%s,%s)''',
                    (key,revision,day,result,verified or exhausted,saved[0],saved[1]))
                if verified or exhausted:
                    continue
            elif verified or exhausted or last[0]>=2:
                db.execute(f'''UPDATE {TABLE} SET outcome=%s,terminal=true,run_id=%s,receipt_digest=%s WHERE
                    schedule_key=%s AND revision=%s AND publication_day=%s AND attempt=%s''',
                    (result,saved[0],saved[1],key,revision,day,last[0]))
                continue
        if last and last[0]>=2:
            db.execute(f'''UPDATE {TABLE} SET outcome='failed',terminal=true,reason='Two interrupted attempts'
                WHERE schedule_key=%s AND revision=%s AND publication_day=%s AND attempt=2''',(key,revision,day))
            continue
        if last:
            db.execute(f'''UPDATE {TABLE} SET outcome='failed',reason='Interrupted attempt was released'
                WHERE schedule_key=%s AND revision=%s AND publication_day=%s AND attempt=%s AND outcome='running' ''',
                (key,revision,day,last[0]))
        attempt=2 if saved else last[0]+1 if last else 1
        db.execute(f'''INSERT INTO {TABLE} (schedule_key,revision,publication_day,attempt,outcome)
            VALUES (%s,%s,%s,%s,'running')''',(key,revision,day,attempt))
        return day,attempt
    return None


class BudgetFetch(OfficialFetch):
    """Bound even failed response transfers within the permitted bytes for this historical day."""
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        original=self.network; remaining=DAY_BYTES
        def limited(url,method,body,headers,limit,deadline,**options):
            nonlocal remaining
            allowance=min(limit,remaining)
            if allowance<=0:
                raise SourceFailure('archive_catchup_byte_budget')
            remaining-=allowance
            result=original(url,method,body,headers,allowance,deadline,**options)
            remaining+=allowance-len(result.raw)
            return result
        self.network=limited


def _run_day(db, row, unit, work, fetch_class, expected_urls):
    key,target,revision=row; day,attempt=unit
    result=backfill(db,key,day,day,work,tasks=1,seconds=90,fetch_class=fetch_class,
                    expected_identity=(target['root'],target['url'],target['profile']),
                    issuer_proof=(revision,expected_urls) if expected_urls else None)
    saved=db.execute('''SELECT receipt_digest,payload FROM public.dentro_iaia_date_range_checkpoint
        WHERE run_id=%s AND root_id=%s AND publication_day=%s ORDER BY attempt DESC LIMIT 1''',
        (result['run_id'],target['root']['id'],day)).fetchone()
    if saved is None:
        raise ValueError('Historical reader returned without a committed dated receipt')
    receipt,payload=saved
    state=outcome(payload,target['profile']['protocol'])
    done=state in ('checked','no_edition','no_publications') or attempt==2
    db.execute(f'''UPDATE {TABLE} SET outcome=%s,terminal=%s,run_id=%s,receipt_digest=%s
        WHERE schedule_key=%s AND revision=%s AND publication_day=%s AND attempt=%s''',
        (state,done,result['run_id'],receipt,key,revision,day,attempt))
    return {'state':state,'scope':target['root']['scope'],'day':str(day),'attempt':attempt,
            'run_id':result['run_id'],'receipt':receipt,'terminal':done}


def tick(db, window, work, *, now=None, fetch_class=BudgetFetch, publisher=None):
    """Reserve and process one historical date under the applicable publisher limits."""
    now=now or datetime.now(timezone.utc); today=now.astimezone(ZONE).date()
    if window.end >= today:
        raise ValueError('Historical windows must end before the current local day')
    if shutil.disk_usage(work).free < 4*1024*MIB + DAY_BYTES:
        return {'state':'storage_floor'}
    if not db.execute('SELECT pg_try_advisory_lock(%s,%s)',LOCK).fetchone()[0]:
        return {'state':'busy'}
    try:
        midnight=now.astimezone(ZONE).replace(hour=0,minute=0,second=0,microsecond=0)
        last,count=db.execute(f'''SELECT (SELECT started_at FROM {TABLE} WHERE attempt>0
            ORDER BY started_at DESC LIMIT 1),(SELECT count(*) FROM {TABLE} WHERE attempt>0 AND started_at >= %s)''',
            (midnight,)).fetchone()
        if publisher is None and (count>=24 or (last and last+timedelta(hours=1)>now)):
            return {'state':'rate_limited'}
        if publisher is not None:
            # Reserve headroom for a listing and several originals. Every subsequent hop is metered.
            reason = publisher.status(90, 16, DAY_BYTES)
            if reason:
                return {'state':reason}
            fetch_class = publisher.fetch
        for row in _routes(db,window,today):
            if not _current(db,row[1],today):
                continue
            try:
                manifest_days=_manifest_days(db,work,row,window)
            except (OSError,ValueError) as exc:
                return {'state':'manifest_unavailable','scope':row[1]['root']['scope'],'reason':str(exc)[:240]}
            with db.transaction():
                unit=_choose_day(db,window,row,now,manifest_days=manifest_days)
            if unit:
                try:
                    return _run_day(db,row,unit,work,fetch_class,manifest_days.get(str(unit[0]),()))
                except PublisherDeferred as exc:
                    db.execute(f"""DELETE FROM {TABLE} WHERE schedule_key=%s AND revision=%s AND publication_day=%s
                        AND attempt=%s AND outcome='running'""",(row[0],row[2],*unit))
                    return {'state':str(exc),'scope':row[1]['root']['scope'],'day':str(unit[0])}
                except (OSError,ValueError) as exc:
                    db.execute(f'''UPDATE {TABLE} SET outcome='failed',terminal=%s,reason=%s
                        WHERE schedule_key=%s AND revision=%s AND publication_day=%s AND attempt=%s''',
                        (unit[1]==2,str(exc)[:240],row[0],row[2],*unit))
                    return {'state':'failed','scope':row[1]['root']['scope'],'day':str(unit[0]),'reason':str(exc)[:240]}
        return {'state':'idle'}
    finally:
        db.execute('SELECT pg_advisory_unlock(%s,%s)',LOCK)


def main():
    """Run a restartable, low-priority bounded historical window on existing approved schedules."""
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('protocol','family','start','end','work'):
        parser.add_argument('--'+name,required=True,type=date.fromisoformat if name in ('start','end') else Path if name=='work' else str)
    parser.add_argument('--issuer-windows',action='store_true')
    args=parser.parse_args(); window=Window(args.protocol,args.family,args.start,args.end)
    from rebuild.listings.archive_publisher_budget import PublisherBudget
    from rebuild.listings.archive_window_worker import preflight
    while True:
        delay=300
        try:
            with connect() as db:
                if args.issuer_windows and window.protocol=='ciga-entity-daily':
                    publisher=PublisherBudget(db)
                    result=preflight(db,window,args.work,publisher=publisher)
                    if result['window']=='idle':
                        result=tick(db,window,args.work,publisher=publisher)
                    delay=1 if result.get('receipt') or result.get('window')=='held' else 20
                else:
                    result=tick(db,window,args.work)
                print(json.dumps(result,ensure_ascii=False),flush=True)
        except OperationalError:
            print('{"state":"database_unavailable"}',flush=True)
        time.sleep(delay)


if __name__=='__main__':
    main()
