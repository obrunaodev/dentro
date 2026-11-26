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

    def test_fresh_enrollment_and_cross_connection_limit_replay_and_fairness(self):
        key,target=self.enroll(71)
        self.enroll(72,first=self.today+timedelta(days=1));self.enroll(73,fresh=31);self.enroll(74,branch='executive')
        self.assertEqual([r[0] for r in archive._routes(self.db,self.window,self.today)],[key])
        previous=self.seed(target,self.window.end,'partial')
        label=target['profile']['entity_label']
        def network(url,*args,**kwargs):
            body=f'<h1>{label}</h1><strong>Não encontramos nenhum resultado para sua consulta.</strong>'
            return Response(url,body.encode(),200,{})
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
