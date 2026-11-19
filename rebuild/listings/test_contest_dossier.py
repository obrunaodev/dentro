"""Verify dossier byte identity, provenance and visible extraction gaps."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date
import os
from threading import Barrier
from unittest import TestCase, skipUnless
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.catalog.act_delivery import publish_act
from rebuild.events.act_snapshots import record_act
from rebuild.events.test_act_snapshots import evidence
from rebuild.listings.contest_dossier import collect, finish
from rebuild.listings.dossier_queue import claim, enroll_act, enroll_edition
from rebuild.listings.dossier_replay import replay


DSN = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
QUEUE = 'public.dentro_iaia_dossier_queue'
GENERATIONS = 'public.dentro_iaia_dossier_evidence_generation'
ORIGINS = 'public.dentro_iaia_dossier_inventory_origin'


class DossierTests(TestCase):
    def test_identical_bytes_preserve_both_origins_and_extract_once(self):
        raw = b'original bytes'
        checksum = digest(raw)
        urls = ['https://banca.example.org/edital.pdf','https://orgao.example.org/edital.pdf']
        calls = []

        class Storage:
            def ensure(self, body):
                calls.append(body)
                return {'content_digest':digest(body)}

        def crawler(notice, policy, window):
            return ({'notice':notice,'status':'complete_supported_graph','gaps':[],
                     'documents':[{'attachments':[{'sha256':checksum,'url':url}]} for url in urls]},
                    {url:{'raw':raw} for url in urls})

        def extract(body, deadline):
            calls.append('extract')
            return ['Primeira página','']

        report, documents, origins = collect({}, {}, date.today(), Storage(), crawler=crawler, extract=extract)
        self.assertNotIn('notice',report)
        self.assertEqual(documents[checksum],(len(raw),['Primeira página','']))
        self.assertEqual(origins,{(url,checksum) for url in urls})
        self.assertEqual(calls,[raw,'extract'])

    def test_reader_reaches_banca_from_notice_without_event_input(self):
        from functools import partial

        from rebuild.blind.handoff import discover
        from rebuild.blind.test_handoff import EVENT, NOTICE, POLICY, ROOT, receipt

        banca = 'https://banca.org.br/events/view'
        pdf = 'https://files.org.br/public/blob'
        pages = {ROOT:'<a href="edicao">Concurso Público 007/2026</a>',
                 EVENT:f'<div class="document">10/11/2026 <a href="{banca}">Clique aqui</a></div>',
                 banca:f'<a href="{pdf}">Download</a>'}

        def fetcher(url, allowed, deadline, *, max_bytes):
            if url == pdf:
                return receipt(url,b'%PDF-1.4 fixture','application/pdf')
            return receipt(url,pages[url])

        class Storage:
            def ensure(self, body):
                return {'content_digest':digest(body)}

        report, _, origins = collect(NOTICE,POLICY,date(2026,11,9),Storage(),
                                     crawler=partial(discover,fetcher=fetcher),
                                     extract=lambda body,deadline: ['Remuneração inicial conforme tabela'])
        self.assertEqual({url for url,_ in origins},{pdf})
        self.assertEqual(report['excerpts']['remuneração'][0]['page'],1)


@skipUnless(DSN, 'Isolated migrated iaia database required')
class DossierQueueTests(TestCase):
    def setUp(self):
        self.db = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(self.db.close)

    def _edition(self, contest, *, source=None, state='queued'):
        day, run, candidate = date.today(), digest(uuid4().bytes), digest(uuid4().bytes)
        source = source or 'https://www.in.gov.br/web/dou/-/edital-12345'
        manifest = {'capture':{'fixture':True},'document_digest':digest(source.encode())}
        payload = {'state':'checked'}
        receipt = digest(canonical(payload))
        self.db.execute('''INSERT INTO public.dentro_iaia_date_range_checkpoint
            (run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload)
            VALUES (%s,'dossier-fixture',%s,1,%s,%s,%s)''', (run,day,digest(b'inputs'),receipt,Jsonb(payload)))
        work = {'id':candidate,'receipt':receipt,'candidate':{'gazette_url':source},
                'manifest':manifest,'approval':{}}
        self.db.execute('''INSERT INTO public.dentro_iaia_daily_edition_intake
            (candidate_id,source_kind,publication_day,run_id,root_id,checkpoint_attempt,receipt_digest,
             candidate,state,manifest,approval)
            VALUES (%s,'dou',%s,%s,'dossier-fixture',1,%s,%s,%s,%s,%s)''',
            (candidate,day,run,receipt,Jsonb(work['candidate']),state,Jsonb(manifest),Jsonb(work['approval'])))
        if state == 'queued':
            enroll_edition(self.db,contest,work)
        return work

    def _expire(self, contest):
        self.db.execute(f"UPDATE {QUEUE} SET leased_until=clock_timestamp() WHERE contest_id=%s", (contest,))

    def test_concurrent_claims_spend_at_most_three_attempts_after_crashes(self):
        contest = uuid4()
        act = evidence(uuid4().hex)
        with self.db.transaction():
            record_act(self.db,act,contest_id=contest)
            enroll_act(self.db,contest,1)
        try:
            barrier = Barrier(2)

            def contend():
                with psycopg.connect(DSN,autocommit=True) as worker:
                    barrier.wait(timeout=5)
                    return claim(worker,contest_id=contest)

            with ThreadPoolExecutor(max_workers=2) as workers:
                jobs = list(workers.map(lambda _: contend(),range(2)))
            job, = [job for job in jobs if job is not None]
            self.assertEqual(job.attempts,1)
            for attempt in (2,3):
                self._expire(contest)
                replacement = claim(self.db,contest_id=contest)
                self.assertEqual(replacement.attempts,attempt)
                self.assertNotEqual(replacement.token,job.token)
                self.assertEqual(finish(self.db,job,None,{},set()),'held')
                job = replacement
            self._expire(contest)
            self.assertIsNone(claim(self.db,contest_id=contest))
            self.assertEqual(self.db.execute(f'SELECT state,attempts,issue FROM {QUEUE} WHERE contest_id=%s',
                (contest,)).fetchone(),('partial',3,'dossier_attempt_budget_exhausted'))
        finally:
            with self.db.transaction():
                for table in (GENERATIONS, QUEUE, 'public.dentro_iaia_official_act_contest',
                              'public.dentro_iaia_official_act_snapshot'):
                    self.db.execute(f'DELETE FROM {table} WHERE contest_id=%s', (contest,))

    def test_act_only_and_cited_opening_share_canonical_queue_and_fence_old_worker(self):
        with self.db.transaction(force_rollback=True):
            authorization = evidence(uuid4().hex)
            first = publish_act(self.db,authorization)
            contest = UUID(first['contest_id'])
            stale = claim(self.db,contest_id=contest)
            self.assertEqual((stale.act_revision, stale.candidate_id),(1,None))
            opening = evidence(uuid4().hex,signed='2026-07-11',stage='edital_published',refs=[authorization])
            opening['identity']['kind'] = 'edital'
            self.assertEqual(publish_act(self.db,opening)['contest_id'],str(contest))
            self.assertEqual(publish_act(self.db,authorization)['status'],'replayed')
            self.assertEqual(finish(self.db,stale,None,{},set()),'held')
            current = claim(self.db,contest_id=contest)
            self.assertEqual((current.generation,current.act_revision,current.attempts),(2,2,1))
            self.assertEqual(finish(self.db,current,None,{},set()),'partial')
            self.assertEqual(self.db.execute(f'SELECT issue FROM {QUEUE} WHERE contest_id=%s',(contest,)).fetchone(),
                             ('verified_act_event_resolution_pending',))
            rows = self.db.execute(f'SELECT generation,act_revision FROM {GENERATIONS} WHERE contest_id=%s ORDER BY 1',
                                   (contest,)).fetchall()
            self.assertEqual(rows,[(1,1),(2,2)])

    def test_retry_origin_identity_and_failed_correction_preserve_successful_inventory(self):
        with self.db.transaction(force_rollback=True):
            opening = evidence(uuid4().hex,stage='edital_published',
                               facts={'official_locator': {'page':'20'},'official_section':'DO3'})
            opening['identity']['kind'] = 'edital'
            source = 'https://www.in.gov.br/web/dou/-/edital-12345'
            opening['source'].update(url=source,document_digest=digest(source.encode()))
            contest = publish_act(self.db,opening)['contest_id']
            work = self._edition(contest,source=source)
            enroll_edition(self.db,contest,work)
            job = claim(self.db,contest_id=contest)
            self.assertEqual(job.generation,2)
            url = 'https://banca.example.org/edital.pdf'
            earlier, digest_ok = (digest(value) for value in (b'old',b'complete'))
            report = {'status':'complete_supported_graph'}
            self.assertEqual(finish(self.db,job,report,{earlier:(3,['Texto',''])},{(url,earlier)}),'pending')
            self.db.execute(f'UPDATE {QUEUE} SET next_attempt=clock_timestamp() WHERE contest_id=%s',(contest,))
            job = claim(self.db,contest_id=contest)
            self.assertEqual(finish(self.db,job,report,{digest_ok:(8,['Texto','Nova'])},{(url,digest_ok)}),'complete')
            correction = deepcopy(opening)
            correction['published_on'] = '2026-07-02'
            correction['source'].update(url='https://www.in.gov.br/web/dou/-/edital-12346',document_digest=digest(b'new'))
            correction['facts']['corrects_dou_locator'] = {'day':opening['published_on'],'section':'DO3','page':'20'}
            self.assertEqual(publish_act(self.db,correction)['contest_id'],contest)
            job = claim(self.db,contest_id=contest)
            self.assertEqual(finish(self.db,job,report,{earlier:(3,['Obsolete'])},{(url,earlier)}),'partial')
            self.assertEqual(self.db.execute(f'''SELECT generation,attempt_report,successful_generation,successful_attempt,
                successful_report FROM {QUEUE} WHERE contest_id=%s''',(contest,)).fetchone(),(3,None,2,2,report))
            self.assertEqual(self.db.execute(f'''SELECT o.content_digest FROM {ORIGINS} o JOIN {QUEUE} q USING (contest_id)
                WHERE o.contest_id=%s AND (o.generation,o.attempt)=(q.successful_generation,q.successful_attempt)''',
                (contest,)).fetchall(),[(digest_ok,)])

    def test_replay_resumes_and_does_not_activate_captured_unapproved_candidate(self):
        with self.db.transaction(force_rollback=True):
            sequence, = self.db.execute('''SELECT coalesce(max(sequence),0)
                FROM public.dentro_iaia_official_act_outbox''').fetchone()
            self.db.execute('''INSERT INTO public.dentro_iaia_dossier_replay_cursor (kind,after_key)
                VALUES ('act',%s) ON CONFLICT (kind) DO UPDATE SET after_key=excluded.after_key''', (str(sequence),))
            first, second = (publish_act(self.db,evidence(uuid4().hex)) for _ in range(2))
            self._edition(first['contest_id'],state='captured')
            for outcome in (first,second):
                self.db.execute(f'DELETE FROM {GENERATIONS} WHERE contest_id=%s',(outcome['contest_id'],))
                self.db.execute(f'DELETE FROM {QUEUE} WHERE contest_id=%s',(outcome['contest_id'],))
            for outcome in (first,second):
                self.assertEqual(replay(self.db,limit=1)['act'],{'examined':1,'eligible':1})
                self.assertEqual(self.db.execute(f'SELECT generation,candidate_id FROM {QUEUE} WHERE contest_id=%s',
                    (outcome['contest_id'],)).fetchone(),(1,None))
            self.assertEqual(replay(self.db,limit=1)['act'],{'examined':0,'eligible':0})
