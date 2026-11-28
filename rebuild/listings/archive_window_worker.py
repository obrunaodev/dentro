"""Checkpoint proved publisher-window negatives and delegate every positive date to its ordinary reader."""
from datetime import datetime, timedelta, timezone
import json
import shutil
import time

from psycopg.types.json import Jsonb

from rebuild.core.encoding import canonical, digest
from rebuild.listings import archive_catchup as history, ciga_window, range_store
from rebuild.transport.http import MIB
from rebuild.transport.bodies import retain

TABLE='public.dentro_iaia_archive_window'


def _reserve(db, row, window, now, publisher=None):
    key,_,rev=row
    args=(key,rev,window.start,window.end)
    prior=db.execute(f'''SELECT attempt,state,evidence_sha256 FROM {TABLE} WHERE
        (schedule_key,revision,first_day,last_day)=(%s,%s,%s,%s) ORDER BY attempt DESC LIMIT 1''',args).fetchone()
    if prior and prior[1]=='ready':
        return args+(prior[0],),prior[2]
    midnight=now.astimezone(history.ZONE).replace(hour=0,minute=0,second=0,microsecond=0)
    last,count=db.execute(f'SELECT max(started_at), count(*) FILTER(WHERE started_at>=%s) FROM {TABLE}',(midnight,)).fetchone()
    if publisher is None and (count>=96 or (last and last+timedelta(minutes=15)>now)):
        return None,None
    attempt=prior[0]+1 if prior else 1
    if prior:
        db.execute(f"""UPDATE {TABLE} SET state='held',reason='Interrupted window observation' WHERE
            (schedule_key,revision,first_day,last_day,attempt)=(%s,%s,%s,%s,%s) AND state='running'""",args+(prior[0],))
    db.execute(f"""INSERT INTO {TABLE}(schedule_key,revision,first_day,last_day,attempt,state)
        VALUES (%s,%s,%s,%s,%s,'running')""",args+(attempt,))
    return args+(attempt,),None


def _update(db,lease,state,*,sha=None,reason=None):
    db.execute(f"""UPDATE {TABLE} SET state=%s,evidence_sha256=%s,reason=%s WHERE
        (schedule_key,revision,first_day,last_day,attempt)=(%s,%s,%s,%s,%s)""",(state,sha,reason,*lease))


def _publish_negatives(db,row,window,proof,sha):
    key,target,revision=row;root=target['root'];positives=set(proof['acts'].values());written=0
    run=digest(canonical(['verified-issuer-window-v1',root,revision,sha]))
    for n in range((window.end-window.start).days+1):
        day=window.start+timedelta(days=n)
        if str(day) in positives:
            continue
        checksum=digest(canonical([root,target['url'],target['profile'],str(day)]))
        prior=db.execute('''SELECT run_id,receipt_digest FROM public.dentro_iaia_date_range_checkpoint
            WHERE root_id=%s AND publication_day=%s AND input_digest=%s ORDER BY recorded_at DESC LIMIT 1''',
            (root['id'],day,checksum)).fetchone()
        # Preserve earlier daily observations even if the portal now lists fewer results.
        if prior and prior[0]!=run:
            continue
        cov={'date':str(day),'status':'verified_no_publications','range_sha256':sha,
             'first':str(window.start),'last':str(window.end),'pages':proof['pages'],'next_url':None}
        payload={'root':root,'root_url':target['url'],'adapter':'portal','day':str(day),'state':'checked',
                 'window':[str(window.start),str(window.end)],'editions':[],'publications':[],'original_documents':[],
                 'gaps':[],'requests':[],'archive_coverage':[cov]}
        stored=range_store.commit(db,run,root['id'],day,1,checksum,payload)
        inserted=db.execute(f"""INSERT INTO {history.TABLE}(schedule_key,revision,publication_day,attempt,
            outcome,terminal,run_id,receipt_digest) VALUES(%s,%s,%s,0,'no_publications',true,%s,%s)
            ON CONFLICT DO NOTHING""",(key,sha,day,run,stored[2]))
        written+=inserted.rowcount
    return written


def preflight(db,window,work,*,now=None,fetch_class=history.BudgetFetch,publisher=None):
    """Check one issuer and attach verified search pages to every proven empty date."""
    now=now or datetime.now(timezone.utc);today=now.astimezone(history.ZONE).date()
    if window.end>=today: raise ValueError('Window must end before today')
    if window.protocol!='ciga-entity-daily': return {'window':'unsupported'}
    if shutil.disk_usage(work).free<4*1024*MIB+ciga_window.MAX_BYTES: return {'window':'storage_floor'}
    if not db.execute('SELECT pg_try_advisory_lock(%s,%s)',history.LOCK).fetchone()[0]:return {'window':'busy'}
    try:
        db.execute(f"""UPDATE {TABLE} SET state='held',reason='Interrupted window observation' WHERE
            state='running' AND started_at<clock_timestamp()-interval '6 hours'""")
        rows=history._routes(db,window,today,preflight=True)
        if not rows: return {'window':'idle'}
        row=rows[0];target=row[1]
        if publisher is not None:
            reason = publisher.status(40, 1+ciga_window.MAX_PAGES, ciga_window.MAX_BYTES)
            if reason:
                return {'window':reason}
            fetch_class = publisher.fetch
        with db.transaction():
            lease,cached=_reserve(db,row,window,now,publisher)
        if not lease:return {'window':'rate_limited'}
        try:
            bodies=work/'bodies'
            bodies.mkdir(mode=0o700,exist_ok=True)
            if cached:
                raw=(bodies/cached).read_bytes()
                if digest(raw)!=cached: raise ValueError('Window proof hash mismatch')
                proof=json.loads(raw)
            else:
                fetch=fetch_class(target['url'],target['profile'],bodies,time.monotonic()+40)
                proof=ciga_window.inspect(target,window.start,window.end,fetch)
                cached=retain(bodies,canonical(proof))
                _update(db,lease,'ready',sha=cached)
            identity=(target['url'],target['profile']['entity_label'],str(window.start),str(window.end))
            if tuple(proof[field] for field in ('root','issuer','start','end'))!=identity:
                raise ValueError('Cached proof does not belong to this source and window')
            enrolled=db.execute('''SELECT 1 FROM public.dentro_iaia_source_recheck_schedule WHERE
                schedule_key=%s AND enabled AND (target->'root',target->'profile',target->>'url')=(%s,%s,%s)''',
                (row[0],Jsonb(target['root']),Jsonb(target['profile']),target['url'])).fetchone()
            if not enrolled or not history._current(db,target,today):
                raise ValueError('Publisher route retired before historical projection')
            written=_publish_negatives(db,row,window,proof,cached)
            _update(db,lease,'complete',sha=cached)
            return {'window':'complete','scope':target['root']['scope'],'receipt':cached,
                    'official_rows':proof['total'],'positive_days':len(set(proof['acts'].values())),
                    'new_empty_dates':written,'listing_requests':proof['requests']}
        except history.PublisherDeferred as exc:
            db.execute(f"""DELETE FROM {TABLE} WHERE
                (schedule_key,revision,first_day,last_day,attempt)=(%s,%s,%s,%s,%s) AND state='running'""",lease)
            return {'window':str(exc),'scope':target['root']['scope']}
        except (OSError,ValueError) as exc:
            _update(db,lease,'held',sha=cached,reason=str(exc)[:240])
            return {'window':'held','scope':target['root']['scope'],'reason':str(exc)[:240]}
    finally:
        db.execute('SELECT pg_advisory_unlock(%s,%s)',history.LOCK)
