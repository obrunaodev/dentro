"""Exercise bounded historian scheduling and immutable dated evidence on isolated PostgreSQL."""
from datetime import date, datetime, timedelta, timezone
from functools import partial
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, skipUnless
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical,digest
from rebuild.listings import archive_catchup as archive, source_ciga
from rebuild.listings.range_http import Response, SourceFailure


class CatchupBoundaries(TestCase):
    def test_campaign_date_scope_and_unproven_empty(self):
        d=date(2025,5,15)
        for protocol,family,span in ((None,'municipal:executive:42',1),('legal-family','municipal:judiciary:42',1),
                                     ('legal-family','municipal:executive:42',31)):
            with self.assertRaises(ValueError):
                archive.Window(protocol,family,d,d+timedelta(days=span))
        for payload,expected in (({'state':'checked'},'empty_unconfirmed'),({'state':'blocked'},'blocked'),
                ({'state':'partial','original_documents':[{}]},'partial'),
                ({'state':'checked','archive_coverage':[{'date':'2025-05-15','status':'verified_no_edition','sha256':'1'*64}]},'no_edition')):
            self.assertEqual(archive.outcome(dict(payload,day=str(d)),'legal-family'),expected)

    def test_failed_transfers_consume_the_reserved_byte_allowance(self):
        used=[]
        def network(url,m,b,h,limit,deadline):
            used.append(limit)
            if len(used)==1:
                return Response(url,b'hello',200,{})
            raise SourceFailure('partial transfer')
        with TemporaryDirectory() as tmp:
            f=archive.BudgetFetch('https://example.gov.br',{'hosts':['example.gov.br']},Path(tmp),time.monotonic()+3,network=network)
            f.network('https://example.gov.br','GET',None,{},64,1)
            with self.assertRaisesRegex(SourceFailure,'partial transfer'):
                f.network('https://example.gov.br','GET',None,{},archive.DAY_BYTES,1)
            with self.assertRaisesRegex(SourceFailure,'byte_budget'):
                f.network('https://example.gov.br','GET',None,{},archive.DAY_BYTES,1)
        self.assertEqual(used,[64,archive.DAY_BYTES-5])


@skipUnless(os.getenv('DENTRO_TEST_ARCHIVE_CATCHUP_DSN'),'Isolated PostgreSQL required')
class CatchupPostgreSQL(TestCase):
    def setUp(self):
        self.db=psycopg.connect(os.environ['DENTRO_TEST_ARCHIVE_CATCHUP_DSN'],autocommit=True)
        self.addCleanup(self.db.close)
        self.today=datetime.now(archive.ZONE).date()
        self.window=archive.Window('ciga-entity-daily','municipal:legislative:42',self.today-timedelta(days=13),self.today-timedelta(days=11))
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work=Path(self.tmp.name)
        self.keys=[]; self.run_ids=[]; self.scopes=[]
        self.addCleanup(self.clean)

    def clean(self):
        self.db.execute('DELETE FROM public.dentro_iaia_archive_window WHERE schedule_key=ANY(%s)',(self.keys,))
        self.db.execute('DELETE FROM public.dentro_iaia_archive_catchup WHERE schedule_key=ANY(%s)',(self.keys,))
        self.db.execute('DELETE FROM public.dentro_iaia_source_recheck_schedule WHERE schedule_key=ANY(%s)',(self.keys,))
        self.db.execute('DELETE FROM public.dentro_iaia_official_source_history WHERE scope=ANY(%s)',(self.scopes,))
        self.db.execute('DELETE FROM public.dentro_iaia_date_range_checkpoint WHERE run_id=ANY(%s)',(self.run_ids,))

    def enroll(self,code,*,first=None,fresh=0,branch='legislative'):
        key=digest(uuid4().bytes); self.keys.append(key)
        scope=f'municipal:{branch}:42:42{code:05d}'; self.scopes.append(scope)
        root={'id':'test-'+key[:22],'scope':scope,'branch':branch,'kind':'publication_directory'}
        url=source_ciga.entity_root(str(90000+code))
        profile={'adapter':'portal','protocol':'ciga-entity-daily','entity_id':str(90000+code),
                 'entity_label':'Câmara de Exemplo','hosts':['diariomunicipal.sc.gov.br']}
        target=dict(root=root,url=url,profile=profile,lookback=2)
        self.db.execute('INSERT INTO public.dentro_iaia_source_recheck_schedule(schedule_key,kind,target,first_day,due_day,available_at) VALUES (%s,\'range\',%s,%s,%s,now())',
                        (key,Jsonb(target),first or self.today,first or self.today))
        self.db.execute("INSERT INTO public.dentro_iaia_official_source_history(scope,kind,route_key,evidence_sha256,observed_on,url,evidence) VALUES (%s,'diario',%s,%s,%s,%s,'{}')",
                        (scope,root['id'],key,self.today-timedelta(days=fresh),url))
        return key,target

    def seed(self,target,day,state):
        checksum=digest(canonical([target['root'],target['url'],target['profile'],str(day)]))
        run=digest(uuid4().bytes); self.run_ids.append(run)
        payload={'day':str(day),'state':state}
        self.db.execute('INSERT INTO public.dentro_iaia_date_range_checkpoint(run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload) VALUES (%s,%s,%s,1,%s,%s,%s)',
                        (run,target['root']['id'],day,checksum,run,Jsonb(payload)))
        return run

    def test_predecessor_search_does_not_spend_daily_attempts(self):
        key,target=self.enroll(331)
        day=self.window.end
        for _ in range(2):
            run=self.seed(target,day,'partial')
            self.db.execute("""UPDATE public.dentro_iaia_date_range_checkpoint
                SET payload=payload || '{"ciga_parent_search":true}'::jsonb WHERE run_id=%s""",(run,))
        now=datetime.now(timezone.utc)
        with self.db.transaction():
            unit=archive._choose_day(self.db,self.window,(key,target,key),now)
        self.assertEqual((day,1),unit)

    def test_fresh_enrollment_and_cross_connection_limit_replay_and_fairness(self):
        key,target=self.enroll(71)
        self.enroll(72,first=self.today+timedelta(days=1));self.enroll(73,fresh=31);self.enroll(74,branch='executive')
        self.assertEqual([r[0] for r in archive._routes(self.db,self.window,self.today)],[key])
        previous=self.seed(target,self.window.end,'partial')
        label=target['profile']['entity_label']
        from rebuild.listings.test_ciga_window import listing
        def network(url,*args,**kwargs):
            body=listing(label,self.window.end,self.window.end,0,[])
            return Response(url,body,200,{})
        with psycopg.connect(os.environ['DENTRO_TEST_ARCHIVE_CATCHUP_DSN'],autocommit=True) as other:
            other.execute('SELECT pg_advisory_lock(%s,%s)',archive.LOCK)
            self.assertEqual(archive.tick(self.db,self.window,self.work)['state'],'busy')
            other.execute('SELECT pg_advisory_unlock(%s,%s)',archive.LOCK)
            result=archive.tick(self.db,self.window,self.work,fetch_class=partial(archive.BudgetFetch,network=network))
            self.run_ids.append(result['run_id'])
            self.assertEqual((result['state'],result['day']),('no_publications',str(self.window.end)))
            self.assertEqual(archive.tick(other,self.window,self.work)['state'],'rate_limited')
        persisted=self.db.execute('SELECT attempt,terminal,outcome,run_id FROM public.dentro_iaia_archive_catchup WHERE schedule_key=%s ORDER BY attempt',(key,)).fetchall()
        self.assertEqual(persisted,[(0,False,'partial',previous),(2,True,'no_publications',result['run_id'])])
        second,_=self.enroll(75)
        self.assertEqual(archive._routes(self.db,self.window,self.today)[0][0],second)

    def test_already_exhausted_and_completed_dates_keep_original_evidence_and_budget(self):
        key,target=self.enroll(77)
        now=datetime.now(timezone.utc)
        newest=self.window.end; middle=newest-timedelta(days=1)
        exhausted=self.seed(target,newest,'blocked')
        self.db.execute('UPDATE public.dentro_iaia_date_range_checkpoint SET attempt=2 WHERE run_id=%s',(exhausted,))
        good=self.seed(target,middle,'checked')
        self.db.execute("""UPDATE public.dentro_iaia_date_range_checkpoint SET payload=payload||'{"original_documents":[{}]}' WHERE run_id=%s""",(good,))
        self.seed(target,self.window.start,'partial'); self.seed(target,self.window.start,'blocked')
        row,=archive._routes(self.db,self.window,self.today)
        self.assertIsNone(archive._choose_day(self.db,self.window,row,now))
        dates=self.db.execute('SELECT publication_day,attempt,terminal,outcome,run_id FROM public.dentro_iaia_archive_catchup WHERE schedule_key=%s ORDER BY publication_day DESC',(key,)).fetchall()
        self.assertEqual(dates[:2],[(newest,0,True,'blocked',exhausted),(middle,0,True,'checked',good)])
        self.assertIn(dates[2][3],('blocked','partial'))
        self.assertTrue(dates[2][2])
        self.assertEqual(archive._routes(self.db,self.window,self.today),[])

    def test_window_skips_only_proven_absence_and_preserves_daily_original_gate(self):
        from rebuild.listings.archive_window_worker import preflight
        from rebuild.listings.test_ciga_window import listing
        key,target=self.enroll(79)
        label=target['profile']['entity_label']; day=self.window.start
        prior=self.seed(target,self.window.end,'partial')
        first=self.window.start;last=self.window.end
        def network(url,*args,**kwargs):
            body=b'issuer' if url==target['url'] else listing(label,first,last,1,[(991,day,label)])
            return Response(url,body,200,{})
        result=preflight(self.db,self.window,self.work,fetch_class=partial(archive.BudgetFetch,network=network))
        self.assertEqual((result['new_empty_dates'],result['positive_days'],result['official_rows']),(1,1,1))
        self.assertEqual(preflight(self.db,self.window,self.work),{'window':'idle'})
        dates=self.db.execute('SELECT publication_day,run_id,payload FROM public.dentro_iaia_date_range_checkpoint WHERE root_id=%s ORDER BY publication_day',(target['root']['id'],)).fetchall()
        self.run_ids.append(dates[0][1])
        self.assertEqual([(d,p['state']) for d,_,p in dates],[(first+timedelta(days=1),'checked'),(last,'partial')])
        self.assertEqual(dates[1][1],prior)
        self.assertEqual(dates[0][2]['archive_coverage'][0]['range_sha256'],result['receipt'])
        row,=archive._routes(self.db,self.window,self.today)
        self.assertEqual(archive._choose_day(self.db,self.window,row,datetime.now(timezone.utc)),(last,2))
        self.assertEqual(archive._choose_day(self.db,self.window,row,datetime.now(timezone.utc)),(first,1))

    def test_invalid_window_falls_back_without_suppressing_any_date(self):
        from rebuild.listings.archive_window_worker import preflight
        from rebuild.listings.test_ciga_window import listing
        key,target=self.enroll(80)
        label=target['profile']['entity_label'];start=self.window.start;end=self.window.end
        invalid=listing(label,start,end,10,[(997,start,label)])
        days = [end-timedelta(days=n) for n in range((end-start).days+1)]
        responses = {source_ciga.search_url(target['url'],d,d):listing(label,d,d,0,[]) for d in days}
        urls = []
        def network(url,*args,**kwargs):
            urls.append(url)
            return Response(url,responses.get(url,invalid),200,{})
        fetch=partial(archive.BudgetFetch,network=network)
        schedule = 'SELECT enabled,due_day,available_at,lease_token FROM public.dentro_iaia_source_recheck_schedule WHERE schedule_key=%s'
        before = self.db.execute(schedule,(key,)).fetchone()
        result = preflight(self.db,self.window,self.work,fetch_class=fetch)
        self.assertEqual(result['window'],'held')
        self.assertIn('Pagination ended',result['reason'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM public.dentro_iaia_date_range_checkpoint WHERE root_id=%s',(target['root']['id'],)).fetchone()[0],0)
        for offset, day in enumerate(days):
            result = archive.tick(self.db,self.window,self.work,fetch_class=fetch,
                                  now=datetime.now(timezone.utc)+timedelta(hours=offset))
            self.run_ids.append(result['run_id'])
            self.assertEqual((result['day'],result['state'],result['terminal']),(str(day),'no_publications',True))
            self.assertEqual(urls.count(source_ciga.search_url(target['url'],day,day)),1)
        self.assertEqual(self.db.execute(schedule,(key,)).fetchone(),before)

    def test_completed_fetch_replays_manifest_without_fetching_and_resumes_partial_projection(self):
        from rebuild.listings import archive_window_worker as worker
        from rebuild.listings.range_http import retain
        key,target=self.enroll(81);now=datetime.now(timezone.utc)
        row,=archive._routes(self.db,self.window,self.today)
        lease,_=worker._reserve(self.db,row,self.window,now)
        bodies=self.work/'bodies';bodies.mkdir()
        proof=dict(root=target['url'],issuer=target['profile']['entity_label'],start=str(self.window.start),
                   end=str(self.window.end),pages=[{'url':target['url'],'sha256':retain(bodies,b'official')}],
                   acts={},total=0,requests=2)
        sha=retain(bodies,canonical(proof));worker._update(self.db,lease,'ready',sha=sha)
        no_network=partial(archive.BudgetFetch,network=lambda *args,**kwargs:self.fail('Unexpected HTTP replay'))
        result=worker.preflight(self.db,self.window,self.work,fetch_class=no_network)
        self.assertEqual((result['new_empty_dates'],result['receipt']),(3,sha))
        # Reproduce loss of the worker after committing the last day, before its final state update.
        worker._update(self.db,lease,'ready',sha=sha)
        resumed=worker.preflight(self.db,self.window,self.work,fetch_class=no_network)
        self.assertEqual((resumed['new_empty_dates'],resumed['receipt']),(0,sha))
        self.assertEqual(worker.preflight(self.db,self.window,self.work,fetch_class=no_network),{'window':'idle'})
        self.run_ids.extend(r[0] for r in self.db.execute('SELECT DISTINCT run_id FROM public.dentro_iaia_date_range_checkpoint WHERE root_id=%s',(target['root']['id'],)))

    def test_publisher_yields_to_daily_traffic_and_persists_limits_after_restart(self):
        from rebuild.listings import archive_publisher_budget as limits
        from rebuild.listings.archive_window_worker import preflight
        key,target=self.enroll(82)
        publisher=limits.PublisherBudget(self.db)
        self.assertEqual(publisher.status(40,13,8*1024**2),'daily_priority')
        self.db.execute("""UPDATE public.dentro_iaia_source_recheck_schedule SET available_at=now()+interval '1 day',
            lease_token=%s,leased_until=now()+interval '1 minute' WHERE schedule_key=%s""",(uuid4(),key))
        self.assertEqual(publisher.status(40,13,8*1024**2),'daily_priority')
        self.db.execute('UPDATE public.dentro_iaia_source_recheck_schedule SET lease_token=NULL,leased_until=NULL WHERE schedule_key=%s',(key,))
        self.assertIsNone(publisher.status(40,13,8*1024**2))
        received=Response(target['url'],b'',429,{'retry-after':'1800'})
        fetch=partial(publisher.fetch,network=lambda *a,**kw:received)
        started,=self.db.execute('SELECT clock_timestamp()').fetchone()
        self.addCleanup(self.db.execute,f'DELETE FROM {limits.TABLE} WHERE started_at>=%s',(started,))
        self.assertEqual(preflight(self.db,self.window,self.work,fetch_class=fetch)['window'],'publisher_backoff')
        self.assertEqual(self.db.execute('SELECT count(*) FROM public.dentro_iaia_archive_window WHERE schedule_key=%s',(key,)).fetchone()[0],0)
        with psycopg.connect(os.environ['DENTRO_TEST_ARCHIVE_CATCHUP_DSN'],autocommit=True) as other:
            restored=limits.PublisherBudget(other)
            self.assertEqual(restored.status(0,1,1),'publisher_backoff')
            status,wait=other.execute(f'SELECT http_status,resume_after-started_at FROM {limits.TABLE} WHERE started_at>=%s',(started,)).fetchone()
            self.assertEqual(status,429)
            self.assertGreater(wait.total_seconds(),1799)
            other.execute(f'UPDATE {limits.TABLE} SET resume_after=NULL,charged_bytes=%s WHERE started_at>=%s',(limits.DAY_BYTES,started))
            self.assertEqual(restored.status(0,1,1),'publisher_budget')
            other.execute(f'UPDATE {limits.TABLE} SET charged_bytes=0 WHERE started_at>=%s',(started,))
            self.assertEqual(restored.status(0,limits.HOUR_REQUESTS,1),'publisher_budget')
        self.assertEqual(archive.tick(self.db,self.window,self.work,fetch_class=fetch)['state'],'publisher_backoff')
        self.assertEqual(self.db.execute('SELECT count(*) FROM public.dentro_iaia_archive_catchup WHERE schedule_key=%s',(key,)).fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM public.dentro_iaia_date_range_checkpoint WHERE root_id=%s',(target['root']['id'],)).fetchone()[0],0)
        self.assertEqual(list(self.work.glob('.checkpoint-*')),[])

    def test_crash_reclaims_only_after_cooldown_with_two_attempt_ceiling(self):
        key,target=self.enroll(76)
        window=archive.Window(self.window.protocol,self.window.family,self.window.start,self.window.start)
        row,=archive._routes(self.db,window,self.today)
        now=datetime.now(timezone.utc)
        self.assertEqual(archive._choose_day(self.db,window,row,now),(window.start,1))
        self.assertIsNone(archive._choose_day(self.db,window,row,now))
        self.assertEqual(archive._choose_day(self.db,window,row,now+timedelta(hours=7)),(window.start,2))
        self.assertIsNone(archive._choose_day(self.db,window,row,now+timedelta(hours=14)))
        self.assertEqual(self.db.execute('SELECT outcome,terminal FROM public.dentro_iaia_archive_catchup WHERE schedule_key=%s ORDER BY attempt',(key,)).fetchall(),[('failed',False),('failed',True)])
        revised=dict(target['profile'],doc_version=2)
        self.db.execute('UPDATE public.dentro_iaia_source_recheck_schedule SET target=jsonb_set(target,\'{profile}\',%s) WHERE schedule_key=%s',(Jsonb(revised),key))
        self.assertNotEqual(archive._routes(self.db,window,self.today)[0][2],row[2])

    def test_cooled_down_slots_cannot_starve_a_ninth_eligible_route(self):
        window=archive.Window(self.window.protocol,self.window.family,self.window.start,self.window.start)
        for code in range(100,109):
            self.enroll(code)
        rows=archive._routes(self.db,window,self.today)
        self.assertEqual(len(rows),8)
        for row in rows:
            archive._choose_day(self.db,window,row,datetime.now(timezone.utc))
        remaining,=archive._routes(self.db,window,self.today)
        self.assertNotIn(remaining[0],{row[0] for row in rows})

    def test_short_daily_read_can_use_the_remaining_hourly_allowance(self):
        from rebuild.listings import archive_publisher_budget as limits
        from rebuild.listings.test_ciga_window import listing
        key,target=self.enroll(120)
        self.db.execute("UPDATE public.dentro_iaia_source_recheck_schedule SET available_at=now()+interval '1 day' WHERE schedule_key=%s",(key,))
        lower,=self.db.execute("SELECT clock_timestamp()-interval '10 minutes'").fetchone()
        self.addCleanup(self.db.execute,f'DELETE FROM {limits.TABLE} WHERE started_at>=%s',(lower,))
        self.db.execute(f'''INSERT INTO {limits.TABLE}(started_at,charged_bytes)
            SELECT %s::timestamptz + n*interval '1 millisecond',12 FROM generate_series(1,620) n''',(lower,))
        publisher=limits.PublisherBudget(self.db)
        day=self.window.end
        response=listing(target['profile']['entity_label'],day,day,0,[])
        publisher.fetch=partial(publisher.fetch,network=lambda url,*a,**kw:Response(url,response,200,{}))
        result=archive.tick(self.db,self.window,self.work,publisher=publisher)
        self.run_ids.append(result['run_id'])
        self.assertEqual(result['state'],'no_publications')
        count,=self.db.execute(f'SELECT count(*) FROM {limits.TABLE} WHERE started_at>=%s',(lower,)).fetchone()
        self.assertEqual(count,622)

    def test_later_issuer_positive_reopens_old_terminal_empty_and_requires_its_original(self):
        from rebuild.listings.archive_window_worker import preflight
        from rebuild.listings.test_ciga_window import listing
        from rebuild.listings.test_municipal_archive_referrals import pdf
        key,target=self.enroll(121)
        day=self.window.start
        window=archive.Window(self.window.protocol,self.window.family,day,day)
        label=target['profile']['entity_label']
        empty=listing(label,day,day,0,[])
        positive=listing(label,day,day,1,[(731,day,label)])
        query=source_ciga.search_url(target['url'],day,day)
        act=source_ciga.ROOT+'atos/731'
        document=source_ciga.ROOT+'arquivosbd/atos/notice.pdf'
        original=pdf(['Official notice.'])
        files={target['url']:b'publisher',query:empty,act:b'<a href="/arquivosbd/atos/notice.pdf">Salvar original</a>',document:original}
        fetch=partial(archive.BudgetFetch,network=lambda url,*a,**kw:Response(url,files[url],200,{}))
        first=archive.tick(self.db,window,self.work,fetch_class=fetch)
        self.run_ids.append(first['run_id'])
        self.assertEqual((first['state'],first['terminal']),('no_publications',True))
        files[query]=positive
        observed=preflight(self.db,window,self.work,fetch_class=fetch)
        self.assertEqual((observed['positive_days'],observed['new_empty_dates']),(1,0))
        files[query]=empty
        later=datetime.now(timezone.utc)+timedelta(hours=1)
        missing=archive.tick(self.db,window,self.work,now=later,fetch_class=fetch)
        self.run_ids.append(missing['run_id'])
        self.assertNotEqual(missing['run_id'],first['run_id'])
        self.assertEqual((missing['state'],missing['terminal']),('partial',False))
        self.db.execute("UPDATE public.dentro_iaia_archive_catchup SET started_at=now()-interval '7 hours' WHERE run_id=%s",(missing['run_id'],))
        files[query]=positive
        recovered=archive.tick(self.db,window,self.work,now=later+timedelta(hours=7),fetch_class=fetch)
        self.assertEqual((recovered['run_id'],recovered['attempt'],recovered['state']),(missing['run_id'],2,'checked'))
        complete=self.db.execute('SELECT payload FROM public.dentro_iaia_date_range_checkpoint WHERE receipt_digest=%s',(recovered['receipt'],)).fetchone()[0]
        self.assertEqual(complete['original_documents'][0]['doc_sha256'],digest(original))
        self.assertEqual(complete['issuer_window_sha256'],observed['receipt'])
        old=self.db.execute('SELECT receipt_digest FROM public.dentro_iaia_date_range_checkpoint WHERE run_id=%s',(first['run_id'],)).fetchone()[0]
        self.assertEqual(old,first['receipt'])
