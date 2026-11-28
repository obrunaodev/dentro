"""Actual CPU, S3 and isolated PG16 proof of native page leases and checkpoints."""
import copy
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4
import psycopg

from rebuild.blind.test_handoff import NOTICE,POLICY,ROOT,WINDOW,receipt
from rebuild.evidence.cli import eligible
from rebuild.evidence.source import load_version
from rebuild.evidence.store import promote
from rebuild.evidence.test_runtime import AUTHORITY, replay_official_emater
from rebuild.listings.routes import register
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.migrations.migrate import apply,load_migrations
from rebuild.native import adapter
from rebuild.native.adapter import extract_page,NativeExtractionError
from rebuild.extraction.cli import storage
from rebuild.extraction.queue import enroll,claim_page,LeaseLost,StaleWork,advance_policy,retry_exhausted
from rebuild.extraction.checkpoint import commit_page
from rebuild.extraction.read import assemble,read_words
from rebuild.extraction.worker import work_batch, work_one

REPO = Path(__file__).resolve().parents[2]


class FailCandidateWrite(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        cursor = super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_native_candidate'):
            raise ConnectionError('Synthetic SQL interruption after candidate write')
        return cursor


class SlowCandidateWrite(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        cursor = super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_native_candidate'):
            super().execute('SELECT pg_sleep(1.2)')
        return cursor


class MetadataOnlyConnection(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        if 'raw_body' in str(query).lower():
            raise AssertionError('D2 authority must not fetch C PDF bodies')
        return super().execute(query,*args,**kwargs)


class ExtractionRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with connect() as connection:
            migrations = load_migrations(REPO/'rebuild/migrations/iaia')
            apply(connection,'iaia',migrations)
            assert apply(connection,'iaia',migrations)==0

    def setUp(self):
        self.connection,self.storage = connect(),storage()
        self.raw = (REPO/'tests/fixtures/collectors/mg_two_pages.pdf').read_bytes()+b'\n% synthetic D2 '+uuid4().hex.encode()+b'\n'
        self.source,self.versions = self.fixture(self.raw)
        self.version = self.versions[0]
        self.content = load_version(self.connection,self.source,'files',*self.version).attachments[0].content_digest
        self.enrolled = enroll(self.connection,self.storage,self.source,'files',*self.version,self.content)
        self.run_id = self.enrolled['run_id']

    def tearDown(self):
        self.connection.close()

    def fixture(self,raw,mirrors=False):
        source = 'd2-synthetic-'+uuid4().hex
        inputs = {'adapter':'handoff-v1','revision':1,'pages':[ROOT],
                  'handoff':{'notice':copy.deepcopy(NOTICE),'policy':copy.deepcopy(POLICY),'window':list(WINDOW)}}
        register(self.connection,source,'files',AUTHORITY,inputs)
        pages = {ROOT:'<a href="edicao">Concurso Público 007/2026</a>',
                 ROOT+'edicao':'<li>10/11/2026 <a href="a.pdf">A</a></li>'+('<li>11/11/2026 <a href="mirror.pdf">B</a></li>' if mirrors else ''),
                 ROOT+'a.pdf':raw,ROOT+'mirror.pdf':raw}
        def fetcher(url,allowed,deadline,*,max_bytes):
            value = pages[url]
            return receipt(url,value,'application/pdf' if isinstance(value,bytes) else 'text/html')
        run(self.connection,source,'files',inputs,route_generation=1,fetcher=fetcher)
        versions = eligible(self.connection,source,'files',100)
        for version in versions:
            promote(self.connection,self.storage,source,'files',*version)
        return source,versions

    def counts(self):
        return self.connection.execute('''SELECT count(*),count(DISTINCT candidate_id)
            FROM public.dentro_iaia_native_candidate WHERE content_digest=%s''',(self.content,)).fetchone()

    def expire(self,claim):
        with connect() as other:
            other.execute("UPDATE public.dentro_iaia_native_page_work SET expires_at=clock_timestamp()-interval '1 second' WHERE run_id=%s AND page=%s",(claim['run_id'],claim['page']))
            other.execute("UPDATE public.dentro_iaia_native_execution_lease SET expires_at=clock_timestamp()-interval '1 second' WHERE cache_key=%s",(claim['cache_key'],))

    def test_a_reverse_completion_and_bounded_ordered_reads(self):
        self.assertEqual(work_one(self.connection,self.storage,self.run_id,page=2)['state'],'native_evidence')
        self.assertEqual(work_one(self.connection,self.storage,self.run_id,page=1)['state'],'native_evidence')
        first = assemble(self.connection,self.run_id,limit=1)
        self.assertEqual([item['page'] for item in first['pages']],[1])
        self.assertEqual(first['next_cursor'],1)
        self.assertNotIn('candidate',first['pages'][0])
        second = assemble(self.connection,self.run_id,after_page=1,limit=1)
        self.assertEqual([item['page'] for item in second['pages']],[2])
        words = read_words(self.connection,self.run_id,1,limit=2)
        self.assertEqual([word['text'] for word in words['words']],['FIRST','PAGE:'])
        self.assertEqual(words['words'][0]['bbox'],[72.0,133.2738,106.668,144.3738])
        self.assertEqual(read_words(self.connection,self.run_id,2)['words'][0]['text'],'SECOND')
        self.assertEqual(self.counts(),(2,2))
        self.assertFalse(first['fact_approval'])

    def test_b_expired_and_rotated_lease_cannot_overwrite(self):
        old = claim_page(self.connection,self.run_id,page=1)
        candidate = extract_page(self.raw,1)
        self.expire(old)
        with connect() as other:
            fresh = claim_page(other,self.run_id,page=1)
            self.assertNotEqual(old['token'],fresh['token'])
            with self.assertRaises(LeaseLost):
                commit_page(self.connection,old,candidate)
            self.assertEqual(commit_page(other,fresh,candidate)['new_candidate'],1)
        with self.assertRaises(LeaseLost):
            commit_page(self.connection,old,candidate)
        self.assertEqual(self.counts(),(1,1))

    def test_c_kill_after_committed_page_resumes_without_republishing(self):
        environment = {**os.environ,'D2_CRASH_RUN':self.run_id}
        child = subprocess.run([sys.executable,'-m','rebuild.extraction.test_runtime'],env=environment,capture_output=True,timeout=30)
        self.assertEqual(child.returncode,73,child.stderr.decode())
        self.assertEqual(self.counts(),(1,1))
        results = work_batch(self.connection,self.storage,self.run_id)
        self.assertEqual([item['page'] for item in results if item['status']=='checkpointed'],[2])
        self.assertEqual(results[-1]['status'],'idle')
        self.assertEqual(self.counts(),(2,2))
        self.assertEqual(assemble(self.connection,self.run_id)['status'],'native_evidence')

    def test_batch_stages_and_inspects_the_body_once_and_zero_times_on_replay(self):
        original_read=self.storage.read
        body_ready=[]

        def observed_read(checksum):
            raw=original_read(checksum)
            body_ready.append(time.monotonic())
            return raw

        with patch.object(self.storage,'read',side_effect=observed_read) as read, \
             patch.object(adapter,'_run',wraps=adapter._run) as tool:
            results=work_batch(self.connection,self.storage,self.run_id,max_pages=2)
            self.assertEqual([(item['page'],item['cache_hit']) for item in results],[(1,False),(2,False)])
            self.assertEqual(read.call_count,1)
            self.assertGreaterEqual(tool.call_args_list[0].args[1],body_ready[0]+adapter.SECONDS)
            commands=[call.args[0] for call in tool.call_args_list]
            self.assertEqual(sum(Path(command[0]).name=='pdfinfo' for command in commands),1)
            pages=[command for command in commands if '-bbox-layout' in command]
            self.assertEqual(len(pages),2)
            self.assertEqual(pages[0][-2],pages[1][-2])
            self.assertFalse(Path(pages[0][-2]).exists())
            self.assertEqual(work_batch(self.connection,self.storage,self.run_id),[{'status':'idle'}])
            self.assertEqual((read.call_count,tool.call_count),(1,len(commands)))

    def test_batch_cutoff_leaves_the_next_page_unclaimed(self):
        started=time.monotonic()
        with patch('rebuild.extraction.worker.time') as clock:
            clock.monotonic.side_effect=[started,started,started,started+91]
            (first,)=work_batch(self.connection,self.storage,self.run_id,max_pages=2)
        self.assertEqual((first['page'],first['status']),(1,'checkpointed'))
        following=assemble(self.connection,self.run_id)['pages'][1]
        self.assertEqual((following['checkpoint'],following['attempts']),('pending',0))
        (second,)=work_batch(self.connection,self.storage,self.run_id,max_pages=1)
        self.assertEqual((second['page'],second['status']),(2,'checkpointed'))

    def test_d_mirror_origins_reuse_global_candidates_and_reads_do_not_extract(self):
        for _ in range(2):
            self.assertFalse(work_one(self.connection,self.storage,self.run_id)['cache_hit'])
        source,versions = self.fixture(self.raw,mirrors=True)
        def forbidden(raw,page):
            raise AssertionError('Cached public evidence must not invoke Poppler again')
        for version in versions:
            other = enroll(self.connection,self.storage,source,'files',*version,self.content)
            for _ in range(2):
                self.assertTrue(work_one(self.connection,self.storage,other['run_id'],extractor=forbidden)['cache_hit'])
            self.assertEqual(enroll(self.connection,self.storage,source,'files',*version,self.content)['new_jobs'],0)
        before = self.counts()
        assemble(self.connection,self.run_id)
        read_words(self.connection,self.run_id,1,limit=1)
        self.assertEqual(self.counts(),before)

    def test_e_ordinary_native_failure_is_audited_and_other_page_continues(self):
        def failing(raw,page):
            if page==1:
                raise NativeExtractionError('Synthetic native tool failure')
            return extract_page(raw,page)
        first = work_one(self.connection,self.storage,self.run_id,extractor=failing)
        self.assertEqual(first['status'],'failed')
        self.assertEqual(work_one(self.connection,self.storage,self.run_id,extractor=failing)['page'],2)
        result = assemble(self.connection,self.run_id)
        self.assertEqual(result['status'],'needs_repair')
        self.assertEqual(result['pages'][0]['failure']['next_step'],'native_repair')
        self.assertEqual(result['pages'][0]['checkpoint'],'failed')

    def test_f_policy_change_revalidates_cache_and_fences_old_work(self):
        for _ in range(2):
            work_one(self.connection,self.storage,self.run_id)
        old_policy = self.enrolled['policy_revision']
        advance_policy(self.connection,old_policy,'Synthetic same-rule policy revision/cache separation check')
        with self.assertRaises(StaleWork):
            assemble(self.connection,self.run_id)
        fresh = enroll(self.connection,self.storage,self.source,'files',*self.version,self.content)
        self.assertNotEqual(fresh['run_id'],self.run_id)
        for _ in range(2):
            self.assertTrue(work_one(self.connection,self.storage,fresh['run_id'])['cache_hit'])
        self.assertEqual(self.counts(),(2,2))
        self.assertEqual(assemble(self.connection,fresh['run_id'])['policy_revision'],old_policy+1)

    def test_g_three_expired_claims_exhaust_then_other_page_remains_available(self):
        for _ in range(3):
            claimed = claim_page(self.connection,self.run_id,page=1)
            self.assertIsNotNone(claimed)
            self.expire(claimed)
        self.assertIsNone(claim_page(self.connection,self.run_id,page=1))
        next_page = claim_page(self.connection,self.run_id)
        self.assertEqual(next_page['page'],2)
        row = self.connection.execute('SELECT state,attempts,failure FROM public.dentro_iaia_native_page_work WHERE run_id=%s AND page=1',(self.run_id,)).fetchone()
        self.assertEqual(row[:2],('exhausted',3))
        self.assertEqual(row[2]['code'],'lease_attempts_exhausted')
        self.assertEqual(retry_exhausted(self.connection,self.run_id,'Synthetic explicit operator retry'),1)
        self.assertIsNotNone(claim_page(self.connection,self.run_id,page=1))

    def test_i_inflight_aliases_share_one_native_execution_and_busy_page_is_fair(self):
        source,versions = self.fixture(self.raw)
        alias = enroll(self.connection,self.storage,source,'files',*versions[0],self.content)['run_id']
        entered,release = threading.Event(),threading.Event()
        calls = []
        def delayed(raw,page):
            calls.append(page)
            if page==1:
                entered.set()
                if not release.wait(8):
                    raise TimeoutError('Synthetic delayed native boundary')
            return extract_page(raw,page)
        def worker():
            with connect() as connection:
                return work_one(connection,storage(),self.run_id,page=1,extractor=delayed)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(worker)
            self.assertTrue(entered.wait(8))
            try:
                self.assertEqual(work_one(self.connection,self.storage,alias,page=1,extractor=delayed)['status'],'idle')
                self.assertEqual(self.connection.execute('SELECT attempts FROM public.dentro_iaia_native_page_work WHERE run_id=%s AND page=1',(alias,)).fetchone()[0],0)
                self.assertEqual(work_one(self.connection,self.storage,alias)['page'],2)
            finally:
                release.set()
            self.assertEqual(pending.result(timeout=8)['status'],'checkpointed')
        self.assertEqual(calls,[1])
        self.assertTrue(work_one(self.connection,self.storage,alias,page=1)['cache_hit'])
        self.assertEqual(self.counts(),(2,2))

    def test_j_global_expiry_rotates_token_and_budget_survives_alias_change(self):
        source,versions = self.fixture(self.raw)
        alias = enroll(self.connection,self.storage,source,'files',*versions[0],self.content)['run_id']
        old = claim_page(self.connection,self.run_id,page=1)
        self.expire(old)
        fresh = claim_page(self.connection,alias,page=1)
        with self.assertRaises(LeaseLost):
            commit_page(self.connection,old,extract_page(self.raw,1))
        self.expire(fresh)
        third = claim_page(self.connection,self.run_id,page=1)
        self.expire(third)
        self.assertIsNone(claim_page(self.connection,alias,page=1))
        row = self.connection.execute('SELECT state,attempts,lifetime_attempts FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s',(old['cache_key'],)).fetchone()
        self.assertEqual(row,('exhausted',3,3))
        self.assertEqual(retry_exhausted(self.connection,alias,'Synthetic global explicit retry'),1)
        self.assertIsNotNone(claim_page(self.connection,alias,page=1))
        self.assertEqual(self.connection.execute('SELECT attempts,lifetime_attempts,operator_retries FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s',(old['cache_key'],)).fetchone(),(1,4,1))

    def test_k_claim_execution_flags_cannot_bypass_global_expiry(self):
        claim = claim_page(self.connection,self.run_id,page=1)
        with connect() as other:
            other.execute("UPDATE public.dentro_iaia_native_execution_lease SET expires_at=clock_timestamp()-interval '1 second' WHERE cache_key=%s",(claim['cache_key'],))
        candidate = extract_page(self.raw,1)
        for changed in ({key:value for key,value in claim.items() if key!='execution_token'},
                        {**claim,'execution_token':None}, {**claim,'cache_key':'0'*64,'execution_token':None}):
            with self.assertRaises(LeaseLost):
                commit_page(self.connection,changed,candidate)
        self.assertEqual(self.counts(),(0,0))
        self.assertEqual(self.connection.execute('SELECT state,decision_id FROM public.dentro_iaia_native_page_work WHERE run_id=%s AND page=1',(self.run_id,)).fetchone(),('leased',None))

    def test_l_sql_failure_rolls_back_candidate_decision_and_audits_failed_page(self):
        with FailCandidateWrite.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            result = work_one(connection,self.storage,self.run_id,page=1)
        self.assertEqual(result['status'],'failed')
        self.assertEqual(self.counts(),(0,0))
        page = assemble(self.connection,self.run_id)['pages'][0]
        self.assertEqual(page['checkpoint'],'failed')
        self.assertIsNone(page['decision'])
        self.assertEqual(page['failure']['code'],'ConnectionError')

    def test_m_expiry_during_candidate_write_rolls_back_all_checkpoint_effects(self):
        claim = claim_page(self.connection,self.run_id,page=1,seconds=1)
        candidate = extract_page(self.raw,1)
        with SlowCandidateWrite.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            with self.assertRaises(LeaseLost):
                commit_page(connection,claim,candidate)
        self.assertEqual(self.counts(),(0,0))
        self.assertIsNone(self.connection.execute('SELECT decision_id FROM public.dentro_iaia_native_page_work WHERE run_id=%s AND page=1',(self.run_id,)).fetchone()[0])
        self.assertEqual(work_one(self.connection,self.storage,self.run_id,page=1)['status'],'checkpointed')

    def test_n_authority_uses_metadata_only_and_read_limits_reject_oversize(self):
        with MetadataOnlyConnection.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            self.assertEqual(work_one(connection,self.storage,self.run_id,page=1)['status'],'checkpointed')
            self.assertEqual(len(assemble(connection,self.run_id,limit=1)['pages']),1)
            self.assertEqual(len(read_words(connection,self.run_id,1,limit=1)['words']),1)
        for limit in (0,101,True):
            with self.assertRaises(ValueError):
                assemble(self.connection,self.run_id,limit=limit)
        with self.assertRaises(ValueError):
            read_words(self.connection,self.run_id,1,limit=1001)

    def test_o_policy_change_during_native_work_blocks_stale_checkpoint(self):
        def changed(raw,page):
            candidate = extract_page(raw,page)
            with connect() as other:
                advance_policy(other,self.enrolled['policy_revision'],'Synthetic in-flight native policy change')
            return candidate
        self.assertEqual(work_one(self.connection,self.storage,self.run_id,page=1,extractor=changed)['status'],'blocked')
        self.assertEqual(self.counts(),(0,0))
        self.assertEqual(self.connection.execute('SELECT state,failure->>\'next_step\' FROM public.dentro_iaia_native_page_work WHERE run_id=%s AND page=1',(self.run_id,)).fetchone(),('blocked','re_enroll'))

    def test_h_actual_retained_emater_d1_body_reaches_native_page(self):
        listing = 'notice-to-files'
        source, _ = replay_official_emater(self.connection, listing)
        (version,) = eligible(self.connection,source,listing,10)
        proof = load_version(self.connection,source,listing,*version)
        self.assertEqual(promote(self.connection,self.storage,source,listing,*version)['new_origins'],1)
        enrolled = enroll(self.connection,self.storage,source,listing,*version,proof.attachments[0].content_digest)
        result = work_one(self.connection,self.storage,enrolled['run_id'],page=1)
        self.assertIn(result['status'],('checkpointed','idle'))
        data = read_words(self.connection,enrolled['run_id'],1,limit=10)
        self.assertTrue(data['words'])
        self.assertEqual(data['method']['name'],'poppler-bbox-layout')


if __name__=='__main__':
    if os.environ.get('D2_CRASH_RUN'):
        with connect() as connection:
            (result,) = work_batch(connection,storage(),os.environ['D2_CRASH_RUN'],max_pages=1)
            assert result['status']=='checkpointed',result
        os._exit(73)
    unittest.main()
