"""Checkpoint nationwide PNCP contract pages and export official leads for source research."""
import argparse
from datetime import date, datetime, timedelta
import json
from time import monotonic, sleep
from zoneinfo import ZoneInfo
from psycopg import OperationalError
from psycopg.types.json import Jsonb
from rebuild.inventory.pncp_contracts import eligibility, identity, official_fetch, publication_page, verified_lead
from rebuild.institutions.sync import connect

TABLE = 'public.dentro_iaia_pncp_contract_page'
LOCAL_ZONE = ZoneInfo('America/Sao_Paulo')


def position(db, day, checked_on=None):
    """Return the next uncommitted page or a completed official publication day."""
    rows, total, count, staged = db.execute(f'''SELECT
            count(*) FILTER (WHERE cardinality(control_ids)>0 OR total_records=0),max(total_records),
            coalesce(sum(cardinality(control_ids)),0),
            coalesce(sum(jsonb_array_length(leads)) FILTER (WHERE cardinality(control_ids)=0 AND total_records>0),0)
            FROM {TABLE} WHERE publication_day=%s AND checked_on=%s''', (day,checked_on or day)).fetchone()
    complete = total is not None and count == total
    return {'day':day.isoformat(), 'next_page':None if complete else rows+1,
            'records_seen':count, 'staged_leads':staged,'total_records':total, 'complete':complete}


def _verify_next_details(db, day, checked_on, page, rows, checksum, fetch):
    with db.transaction():
        saved = db.execute(f'''SELECT index_sha256,leads FROM {TABLE}
            WHERE publication_day=%s AND checked_on=%s AND page_number=%s
            AND total_records>0 AND cardinality(control_ids)=0''', (day, checked_on, page)).fetchone()
    if saved and saved[0] != checksum:
        raise ValueError('Staged PNCP page identity changed; fresh observation required')
    # A dense page can span several polls. Only a complete snapshot is visible to the verifier.
    leads = list(saved[1]) if saved else []
    known = {lead['control'] for lead in leads}
    pending = [row for row in rows if eligibility(row) and row['numeroControlePNCP'] not in known]
    chunk = pending[:12]
    leads.extend(verified_lead(row, fetch) for row in chunk)
    return leads, len(chunk), len(chunk) == len(pending)


def advance(db, day, fetch=official_fetch, *, checked_on=None):
    """Fetch outside the lock and atomically retain the complete page and its distinct verified leads."""
    if type(day) is not date or checked_on is not None and (type(checked_on) is not date or checked_on < day):
        raise ValueError('A concrete publication date is required')
    checked_on = checked_on or day
    with db.transaction():
        prior = position(db, day, checked_on)
    page = prior['next_page']
    if page is None:
        return prior
    rows, total, url, checksum = publication_page(day, page, fetch)
    codes = [identity(row)[0] for row in rows]
    leads, fetched, page_done = _verify_next_details(db, day, checked_on, page, rows, checksum, fetch)
    with db.transaction():
        # Concurrent processes may fetch the same page, but only one may advance the day.
        db.execute('SELECT pg_advisory_xact_lock(%s,%s)', (778142,day.toordinal()))
        current = position(db,day,checked_on)
        if current != prior:
            return current
        if prior['total_records'] not in (None,total) or db.execute(
                f'SELECT 1 FROM {TABLE} WHERE publication_day=%s AND checked_on=%s AND control_ids && %s::text[] LIMIT 1',
                (day,checked_on,codes)).fetchone():
            raise ValueError('PNCP page membership changed; the day remains unverified')
        db.execute(f'''INSERT INTO {TABLE}
            (publication_day,checked_on,page_number,total_records,index_url,index_sha256,control_ids,leads)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (publication_day,checked_on,page_number) DO UPDATE SET
            control_ids=EXCLUDED.control_ids,leads=EXCLUDED.leads,recorded_at=clock_timestamp()''',
            (day,checked_on,page,total,url,checksum,codes if page_done else [],Jsonb(leads)))
        progress=position(db, day, checked_on) | {'checked_on':checked_on.isoformat(),'page':page,
                                                  'new_leads':fetched}
        if progress['complete']:
            from rebuild.inventory.pncp_scout_handoff import enqueue_leads
            progress['discovery_requests']=enqueue_leads(db,lead_handoff(db,day,day))
        return progress


def lead_handoff(db, first, last):
    """Export corporate identities and exact official evidence; a contest still requires an opening."""
    if type(first) is not date or type(last) is not date or not 0 <= (last-first).days <= 31:
        raise ValueError('A bounded search window of up to 32 calendar days is required')
    rows = db.execute(f'''WITH finished AS (
            SELECT publication_day,checked_on FROM {TABLE} WHERE publication_day BETWEEN %s AND %s
            GROUP BY publication_day,checked_on HAVING sum(cardinality(control_ids))=max(total_records)
        ), latest AS (SELECT DISTINCT ON (publication_day) * FROM finished ORDER BY publication_day,checked_on DESC)
        SELECT DISTINCT ON (lead->>'control') lead FROM {TABLE} pages JOIN latest USING (publication_day,checked_on),
        LATERAL jsonb_array_elements(pages.leads) lead ORDER BY lead->>'control',checked_on DESC,publication_day DESC''',
        (first,last))
    return [row[0] for row in rows]


def scheduled_day(db, since, today, held):
    """Recheck two closed publication days, then catch up from the configured enrollment date."""
    if type(since) is not date or type(today) is not date or since > today:
        raise ValueError('An enrollment day no later than today is required')
    recent = [today-timedelta(days=offset) for offset in (1,2) if today-timedelta(days=offset) >= since]
    with db.transaction():
        for day in recent:
            if day not in held and not position(db,day,today)['complete']:
                return day, today
        row=db.execute(f'''WITH finished AS (
            SELECT publication_day FROM {TABLE} WHERE publication_day >= %s
            GROUP BY publication_day,checked_on HAVING sum(cardinality(control_ids))=max(total_records))
            SELECT d::date FROM generate_series(%s::date,%s::date,interval '1 day') d
            WHERE d::date != ALL(%s::date[]) AND NOT EXISTS
            (SELECT 1 FROM finished WHERE publication_day=d::date) ORDER BY d LIMIT 1''',
            (since,since,today-timedelta(days=1),list(held))).fetchone()
    return (row[0],row[0]) if row else None


def maintain(since):
    """Use at most one national page each minute and delay a failed day while others proceed."""
    held={}
    while True:
        today=datetime.now(LOCAL_ZONE).date()
        held={day:until for day,until in held.items() if until > monotonic()}
        day=None
        try:
            with connect() as db:
                scheduled=scheduled_day(db,since,today,held)
                if scheduled:
                    day,checked_on=scheduled
                    progress=advance(db,day,checked_on=checked_on)
                    print(json.dumps(progress),flush=True)
        except (KeyError,OSError,OperationalError,ValueError) as error:
            if day: held[day]=monotonic()+900
            print(json.dumps({'day':str(day),'state':'held','error':type(error).__name__,
                              'reason':str(error)[:160] if isinstance(error,ValueError) else None}),flush=True)
        sleep(60)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    scope=parser.add_mutually_exclusive_group(required=True)
    scope.add_argument('--day',type=date.fromisoformat)
    scope.add_argument('--maintain-from',type=date.fromisoformat)
    parser.add_argument('--pages',type=int,choices=range(1,33),default=1)
    parser.add_argument('--leads',action='store_true')
    args=parser.parse_args()
    if args.maintain_from:
        maintain(args.maintain_from)
        return
    with connect() as db:
        if args.leads:
            print(json.dumps(lead_handoff(db, args.day, args.day), ensure_ascii=False))
            return
        for _ in range(args.pages):
            progress=advance(db,args.day)
            print(json.dumps(progress),flush=True)
            if progress['complete']:
                break


if __name__=='__main__':
    main()
