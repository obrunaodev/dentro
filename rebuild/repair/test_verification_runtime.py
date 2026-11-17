"""Actual PG/S3/CPU mechanics with explicitly synthetic independent-model I/O, not Qwen acceptance."""
from concurrent.futures import ThreadPoolExecutor
import base64
import copy
import os
from pathlib import Path
import threading
import time
import unittest
from uuid import uuid4

import psycopg

from rebuild.extraction.cli import storage
from rebuild.extraction.queue import LeaseLost,StaleWork
from rebuild.institutions.source import canonical,digest
from rebuild.listings.routes import revoke
from rebuild.listings.runner import connect
from rebuild.native.pixel_vision import PixelVisionProvider
from rebuild.native.test_pixel_vision import endpoint,PINS
from .scan import recover
from .test_scan_runtime import native_run,REPO
from .test_verification_binding import worker_profile,fixture_receipt
from .verification_plan import regions
from .verification_store import verify_page,advance_policy,retry_region
from .verification_read import decisions,evidence


class FixtureProvider:
    def __init__(self,observations,label,after_word=0,state='transcribed',mutate=None):
        self.identity = worker_profile(label)
        self.calls = []
        self.state,self.callback = state,None
        self.responses = {}
        for region in regions(observations,after_word=after_word,limit=16)['regions']:
            text = ' '.join(w['text'] for w in observations['words'][region['start_word']:region['end_word']])
            self.responses[tuple(region['target'])]=mutate(text) if mutate else text

    def profile(self):
        return copy.deepcopy(self.identity)

    def transcribe(self,raw,page,target,context):
        self.calls.append((digest(raw),page,target,context))
        result = fixture_receipt(raw,page,target,context,self.identity,
                                 self.responses[target] if self.state=='transcribed' else None,self.state)
        return self.callback(result) if self.callback else result


class InterruptDecision(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        result = super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_pixel_span_decision'):
            raise ConnectionError('Synthetic verification SQL interruption')
        return result


class ExpireAlias(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        result = super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_pixel_verification_alias'):
            super().execute("UPDATE public.dentro_iaia_native_execution_lease SET expires_at=clock_timestamp()-interval '1 second' WHERE cache_key=%s",(args[0][0],))
        return result


class VerificationMechanics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection,cls.client = connect(),storage()
        cls.label = uuid4().hex
        # Synthetic verifier evidence must never qualify the unchanged official scan digest.
        cls.raw = (REPO/'tests/fixtures/collectors/scanned_official_act.pdf').read_bytes()+b'\n% synthetic-verifier '+cls.label.encode()+b'\n'
        cls.source,cls.run_id,_ = native_run(cls.connection,cls.client,cls.raw)
        result = recover(cls.connection,cls.client,cls.run_id,1)
        cls.ocr_id = result['candidate_id']
        cls.observations = cls.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(cls.ocr_id,)).fetchone()[0]
        cls.base_provider = FixtureProvider(cls.observations,'base-'+cls.label)
        cls.base = verify_page(cls.connection,cls.client,cls.run_id,1,cls.ocr_id,provider=cls.base_provider,max_regions=1)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def provider(self,label,**kwargs):
        return FixtureProvider(self.observations,label+'-'+self.label,**kwargs)

    def work(self,provider,**kwargs):
        return verify_page(self.connection,self.client,self.run_id,1,self.ocr_id,provider=provider,max_regions=1,**kwargs)

    def evidence(self,result):
        return evidence(self.connection,self.run_id,1,self.ocr_id,result['regions'][0]['decision_id'])

    def test_a_automatic_window_cache_and_source_bound_character_refs(self):
        result = self.work(self.base_provider)
        self.assertEqual(len(self.base_provider.calls),1)
        self.assertEqual((result['regions'][0]['new_candidate'],result['regions'][0]['new_alias'],result['regions'][0]['new_decision']),(0,0,0))
        observed = self.evidence(result)
        self.assertTrue(observed['current']['span_fully_supported'])
        self.assertFalse(observed['fact_approval'])
        self.assertFalse(observed['page_approval'])

    def test_b_opposed_current_proofs_dispute_and_cursor_preserves_variants(self):
        provider = self.provider('opposed',mutate=lambda text:('X' if text[0]!='X' else 'Y')+text[1:])
        self.work(provider)
        observed = self.evidence(self.base)
        self.assertTrue(observed['candidate_alignment']['span_fully_supported'])
        self.assertTrue(observed['current']['disputed'])
        self.assertFalse(observed['current']['span_fully_supported'])
        seen,cursor = [],None
        while True:
            page = decisions(self.connection,self.run_id,1,self.ocr_id,after=cursor,limit=1)
            seen.extend(row['decision_id'] for row in page['decisions'])
            if page['next_cursor'] is None:
                break
            cursor = tuple(page['next_cursor'])
        self.assertEqual(len(seen),2)
        self.assertEqual(len(set(seen)),2)

    def test_c_native_bypass_precedes_provider_inspection(self):
        raw = (REPO/'tests/fixtures/collectors/mg_two_pages.pdf').read_bytes()+b'\n% bypass '+uuid4().hex.encode()+b'\n'
        _,run_id,_ = native_run(self.connection,self.client,raw)
        class Forbidden:
            def profile(self):
                raise AssertionError('Native evidence must bypass provider profile')
            def transcribe(self,*args):
                raise AssertionError('Native evidence must bypass pixels')
        result = verify_page(self.connection,self.client,run_id,1,'0'*64,provider=Forbidden())
        self.assertEqual(result['status'],'native_bypass')

    def test_d_wrong_ordinal_preserves_disputed_marker_and_exact_digits(self):
        provider = self.provider('ordinal',after_word=154,mutate=lambda text:text.replace('18º','18ª'))
        result = self.work(provider,after_word=154)
        decision = result['regions'][0]['candidate_alignment']
        self.assertIn({'word':154,'start':2,'end':3,'verifier_start':2,'verifier_end':3},decision['disputed'])
        self.assertTrue(any(s['word']==154 and s['start']==0 and s['end']==2 for s in decision['supported']))
        self.assertEqual(self.observations['words'][154]['text'],'18º')

    def test_e_unavailable_then_real_fixture_does_not_override_proof(self):
        provider = self.provider('availability',after_word=33,state='unavailable')
        first = self.work(provider,after_word=33)
        self.assertEqual(first['regions'][0]['status'],'pending')
        provider.state='transcribed'
        second = self.work(provider,after_word=33)
        self.assertTrue(self.evidence(second)['current']['span_fully_supported'])
        self.work(provider,after_word=33)
        self.assertEqual(len(provider.calls),2)

    def test_f_source_change_during_transport_cannot_publish(self):
        source,run_id,_ = native_run(self.connection,self.client,self.raw)
        recover(self.connection,self.client,run_id,1)
        provider = self.provider('revoked')
        def changed(result):
            with connect() as other:
                revoke(other,source,'files',1,'Synthetic in-flight pixel source revocation')
            return result
        provider.callback=changed
        with self.assertRaises(StaleWork):
            verify_page(self.connection,self.client,run_id,1,self.ocr_id,provider=provider,max_regions=1)
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_pixel_verification_candidate WHERE profile_digest=%s',(provider.identity['profile_digest'],)).fetchone()[0],0)

    def test_g_late_expiry_and_sql_interruption_roll_back_all_new_records(self):
        for connection_class in (ExpireAlias,InterruptDecision):
            provider = self.provider(connection_class.__name__)
            with connection_class.connect(os.environ['DATABASE_DSN'],autocommit=True,
                    password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
                with self.subTest(kind=connection_class.__name__),self.assertRaises((LeaseLost,ConnectionError)):
                    verify_page(connection,self.client,self.run_id,1,self.ocr_id,provider=provider,max_regions=1)
            self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_pixel_verification_candidate WHERE profile_digest=%s',(provider.identity['profile_digest'],)).fetchone()[0],0)
            self.assertEqual(self.work(provider)['regions'][0]['candidate_alignment']['state'],'supported')

    def test_h_concurrent_alias_coalesces_before_model_boundary(self):
        _,alias,_ = native_run(self.connection,self.client,self.raw)
        recover(self.connection,self.client,alias,1)
        provider = self.provider('concurrent')
        entered,release = threading.Event(),threading.Event()
        def delayed(result):
            entered.set()
            if not release.wait(8):
                raise TimeoutError('Synthetic model boundary wait')
            return result
        provider.callback=delayed
        def worker():
            with connect() as connection:
                return verify_page(connection,storage(),self.run_id,1,self.ocr_id,provider=provider,max_regions=1)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(worker)
            self.assertTrue(entered.wait(8))
            try:
                busy = verify_page(self.connection,self.client,alias,1,self.ocr_id,provider=provider,max_regions=1)['regions'][0]
                self.assertEqual((busy['status'],busy['attempts'],busy['lifetime_attempts'],busy['operator_retries']),('busy',1,1,0))
            finally:
                release.set()
            pending.result(timeout=15)
        self.assertEqual(len(provider.calls),1)
        self.assertEqual(self.work(provider)['regions'][0]['new_decision'],0)

    def test_i_exhaustion_requires_audited_cas_retry_and_replay_cannot_reset(self):
        provider = self.provider('retry',after_word=80,state='unavailable')
        for _ in range(3):
            self.work(provider,after_word=80)
        exhausted = self.work(provider,after_word=80)['regions'][0]
        self.assertEqual((exhausted['status'],exhausted['attempts'],exhausted['lifetime_attempts'],exhausted['operator_retries']),('exhausted',3,3,0))
        self.assertEqual(len(provider.calls),3)
        options = {'provider':provider,'after_word':80,'expected_lifetime':3,'reason':'Synthetic qualified-provider retry'}
        grant = retry_region(self.connection,self.run_id,1,self.ocr_id,**options)
        self.assertEqual((grant['lifetime_attempts'],grant['operator_retries'],grant['new_attempt_budget']),(3,1,3))
        self.work(provider,after_word=80)
        with self.assertRaises(StaleWork):
            retry_region(self.connection,self.run_id,1,self.ocr_id,**options)
        provider.state='transcribed'
        result = self.work(provider,after_word=80)
        self.assertTrue(self.evidence(result)['current']['span_fully_supported'])
        lifetime,operators,reason = self.connection.execute('''SELECT lifetime_attempts,operator_retries,last_retry_reason
            FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s''',(grant['cache_key'],)).fetchone()
        self.assertEqual((lifetime,operators,reason),(5,1,options['reason']))

    def test_j_current_proof_budget_overflow_returns_unknown_not_supported(self):
        first = None
        for index in range(65):
            result = self.work(self.provider('overflow-'+str(index),after_word=100),after_word=100)
            if first is None:
                first=result
        current = self.evidence(first)['current']
        self.assertEqual(current['state'],'unknown_budget')
        self.assertTrue(current['budget_exhausted'])
        self.assertEqual(current['supported'],[])

    def test_k_read_union_holds_writer_fence_and_next_read_sees_new_dispute(self):
        base = self.work(self.provider('read-base',after_word=60),after_word=60)
        opposed = self.provider('read-opposed',after_word=60,mutate=lambda text:('X' if text[0]!='X' else 'Y')+text[1:])
        entered,release = threading.Event(),threading.Event()
        application = 'd32-read-fence-'+uuid4().hex
        class PausedRead(psycopg.Connection):
            def execute(self,query,*args,**kwargs):
                result = super().execute(query,*args,**kwargs)
                if str(query).lstrip().startswith('SELECT decision FROM public.dentro_iaia_pixel_span_decision'):
                    entered.set()
                    if not release.wait(8):
                        raise TimeoutError('Synthetic evidence-read I/O boundary wait')
                return result
        def reader():
            with PausedRead.connect(os.environ['DATABASE_DSN'],autocommit=True,
                    password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
                return evidence(connection,self.run_id,1,self.ocr_id,base['regions'][0]['decision_id'])
        def writer():
            with connect() as connection:
                connection.execute("SELECT set_config('application_name',%s,false)",(application,))
                return verify_page(connection,storage(),self.run_id,1,self.ocr_id,provider=opposed,after_word=60,max_regions=1)
        with ThreadPoolExecutor(max_workers=2) as pool:
            reading = pool.submit(reader)
            self.assertTrue(entered.wait(8))
            writing = pool.submit(writer)
            try:
                waiting = None
                for _ in range(200):
                    waiting = self.connection.execute('SELECT wait_event_type FROM pg_stat_activity WHERE application_name=%s',(application,)).fetchone()
                    if waiting==('Lock',):
                        break
                    time.sleep(.01)
                self.assertEqual(waiting,('Lock',))
                self.assertFalse(writing.done())
            finally:
                release.set()
            snapshot = reading.result(timeout=10)
            writing.result(timeout=10)
        self.assertTrue(snapshot['current']['span_fully_supported'])
        self.assertTrue(snapshot['read_time_evidence'])
        self.assertFalse(snapshot['write_capability'])
        self.assertTrue(self.evidence(base)['current']['disputed'])

    def test_l_actual_pixel_worker_and_http_stub_flow_through_normal_storage(self):
        with endpoint() as (url,server):
            provider = PixelVisionProvider(url,PINS,admitted=True)
            result = self.work(provider,after_word=154)
            repeated = self.work(provider,after_word=154)
            self.assertEqual(len(server.requests),1)
            self.assertEqual(repeated['regions'][0]['new_candidate'],0)
            observed = self.evidence(result)
            self.assertEqual(observed['candidate']['raw_response'].encode(),server.responses[0])
            image = base64.b64decode(server.requests[0]['messages'][0]['images'][0],validate=True)
            self.assertEqual(digest(image),observed['candidate']['target']['render_sha256'])
            self.assertEqual(observed['candidate']['document_sha256'],digest(self.raw))
            self.assertFalse(observed['fact_approval'])

    def test_y_verifier_policy_change_withholds_old_and_reuses_raw_candidate(self):
        previous = self.base['verification_policy_revision']
        advance_policy(self.connection,previous,'Synthetic verification-policy revalidation')
        with self.assertRaises(ValueError):
            self.evidence(self.base)
        result = self.work(self.base_provider)
        self.assertEqual(len(self.base_provider.calls),1)
        self.assertEqual(result['regions'][0]['new_candidate'],0)
        self.assertEqual(result['regions'][0]['new_decision'],1)

    def test_z_revocation_withholds_cached_reads_and_unused_table_stays_empty(self):
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_pixel_character_state').fetchone()[0],0)
        revoke(self.connection,self.source,'files',1,'Synthetic current pixel-read revocation')
        with self.assertRaises(StaleWork):
            self.work(self.base_provider)
        with self.assertRaises(StaleWork):
            decisions(self.connection,self.run_id,1,self.ocr_id)


if __name__=='__main__':
    unittest.main()
