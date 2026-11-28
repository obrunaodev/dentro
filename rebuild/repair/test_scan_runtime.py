"""Actual scan recovery/cache tests; every OCR-only literal remains unverified."""
from concurrent.futures import ThreadPoolExecutor
import copy
import io
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
from pypdf import PdfReader,PdfWriter
from pypdf.generic import RectangleObject

from rebuild.blind.test_handoff import NOTICE,POLICY,ROOT,WINDOW,receipt
from rebuild.evidence.cli import eligible
from rebuild.evidence.store import promote
from rebuild.evidence.storage import StorageError
from rebuild.evidence.test_runtime import AUTHORITY
from rebuild.extraction.cli import storage
from rebuild.extraction.queue import enroll,LeaseLost,StaleWork
from rebuild.extraction.worker import work_one
from rebuild.core.encoding import canonical, digest
from rebuild.listings.routes import register,revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.migrations.migrate import apply,load_migrations
from rebuild.native.ocr import inspect_ocr,ocr_page
from rebuild.native.adapter import extract_page
from rebuild.repair.scan import recover
from rebuild.repair.scan_policy import decide
from rebuild.repair.scan_read import words

REPO = Path(__file__).resolve().parents[2]


def native_run(connection,client,raw,extractor=None):
    source = 'd32-fixture-'+uuid4().hex
    inputs = {'adapter':'handoff-v1','revision':1,'pages':[ROOT],
              'handoff':{'notice':copy.deepcopy(NOTICE),'policy':copy.deepcopy(POLICY),'window':list(WINDOW)}}
    register(connection,source,'files',AUTHORITY,inputs)
    pages = {ROOT:'<a href="edicao">Concurso Público 007/2026</a>',
             ROOT+'edicao':'<li>10/11/2026 <a href="a.pdf">Source-byte fixture</a></li>',ROOT+'a.pdf':raw}
    def fetched(url,allowed,deadline,*,max_bytes):
        value = pages[url]
        return receipt(url,value,'application/pdf' if isinstance(value,bytes) else 'text/html')
    run(connection,source,'files',inputs,route_generation=1,fetcher=fetched)
    version = eligible(connection,source,'files',10)[0]
    promote(connection,client,source,'files',*version)
    enrolled = enroll(connection,client,source,'files',*version,digest(raw))
    options = {} if extractor is None else {'extractor':extractor}
    native = work_one(connection,client,enrolled['run_id'],page=1,**options)
    if native['status']!='checkpointed':
        raise AssertionError(native)
    return source,enrolled['run_id'],native['candidate_id']


class FailOCRWrite(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        result = super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_ocr_candidate'):
            raise ConnectionError('Synthetic OCR SQL interruption')
        return result


class ExpireAfterOCRWrite(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        result = super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_ocr_candidate'):
            super().execute("UPDATE public.dentro_iaia_native_execution_lease SET expires_at=clock_timestamp()-interval '1 second' WHERE cache_key=%s",(args[0][0],))
        return result


class ExpireAfterAliasWrite(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        result = super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_ocr_request_alias'):
            super().execute("UPDATE public.dentro_iaia_native_execution_lease SET expires_at=clock_timestamp()-interval '1 second' WHERE cache_key=%s",(args[0][0],))
        return result


class ScanRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection,cls.client = connect(),storage()
        apply(cls.connection,'iaia',load_migrations(REPO/'rebuild/migrations/iaia'))
        cls.raw = (REPO/'tests/fixtures/collectors/scanned_official_act.pdf').read_bytes()
        # Cold-path tests need unique requested regions even on repeated DB runs.
        cls.offset = int(uuid4().hex[:8],16)/100000000000
        cls.content = digest(cls.raw)
        cls.source,cls.run_id,cls.native_id = native_run(cls.connection,cls.client,cls.raw)
        cls.native_before = cls.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(cls.native_id,)).fetchone()[0]
        cls.runtime = inspect_ocr()
        cls.result = recover(cls.connection,cls.client,cls.run_id,1)
        cls.candidate = cls.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(cls.result['candidate_id'],)).fetchone()[0]
        cls.context = {'content_digest':cls.content,'page_count':1}
        print(json.dumps({'word_count':len(cls.candidate['words']),'literal_verified':False,
                          'traineddata_manifest_sha256':cls.runtime['traineddata_manifest_sha256'],
                          'new_candidate':cls.result['new_candidate'],'new_decision':cls.result['new_decision']}),flush=True)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def test_a_actual_high_confidence_ordinal_is_preserved_but_never_verified(self):
        wrong = next(word for word in self.candidate['words'] if word['text']=='18º')
        self.assertGreater(wrong['confidence'],95)
        self.assertFalse(self.result['literal_verified'])
        self.assertFalse(self.result['fact_approval'])
        self.assertEqual(self.result['decision']['accepted_word_orders'],[])
        self.assertIn(wrong['order'],self.result['decision']['ordinal_word_orders'])
        self.assertEqual(self.result['decision']['pending_word_ranges'][0]['end_exclusive'],len(self.candidate['words']))
        self.assertEqual(self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(self.native_id,)).fetchone()[0],self.native_before)

    def test_b_cache_replay_and_bounded_reads_invoke_no_ocr(self):
        def forbidden(*args,**kwargs):
            raise AssertionError('Cached observation must not run OCR')
        repeated = recover(self.connection,self.client,self.run_id,1,ocr=forbidden)
        self.assertEqual((repeated['new_candidate'],repeated['new_decision']),(0,0))
        observed = words(self.connection,self.run_id,1,repeated['candidate_id'],limit=3)
        self.assertEqual(len(observed['words']),3)
        self.assertFalse(observed['literal_verified'])
        self.assertEqual(observed['render_sha256'],self.candidate['render_sha256'])
        with self.assertRaises(ValueError):
            words(self.connection,self.run_id,1,repeated['candidate_id'],limit=1001)

    def test_c_accepted_native_bypasses_ocr_and_tool_inspection(self):
        raw = (REPO/'tests/fixtures/collectors/mg_two_pages.pdf').read_bytes()
        _,run_id,native_id = native_run(self.connection,self.client,raw)
        def forbidden(*args,**kwargs):
            raise AssertionError('Accepted native must bypass OCR and runtime inspection')
        result = recover(self.connection,self.client,run_id,1,ocr=forbidden,inspector=forbidden)
        self.assertEqual(result['status'],'native_bypass')
        self.assertEqual(result['native_candidate_id'],native_id)

    def test_d_crop_maps_to_original_page_and_stays_pending(self):
        crop = (180.0,130.0,450.0,165.0)
        result = recover(self.connection,self.client,self.run_id,1,crop=crop)
        observed = words(self.connection,self.run_id,1,result['candidate_id'],limit=100)
        self.assertIn('CONCURSO',[word['text'] for word in observed['words']])
        self.assertEqual(observed['requested_crop'],list(crop))
        self.assertTrue(all(word['bbox'][0]>=179 for word in observed['words']))
        self.assertFalse(result['literal_verified'])
        with self.assertRaises(ValueError):
            recover(self.connection,self.client,self.run_id,1,crop=(-1,0,10,10))

    def test_e_confidence_cannot_promote_and_foreign_context_is_rejected(self):
        changed = copy.deepcopy(self.candidate)
        for word in changed['words']:
            word['confidence']=100
        dimensions = (self.native_before['width'],self.native_before['height'])
        decision = decide(changed,self.context,1,None,self.runtime,native_dimensions=dimensions)
        self.assertEqual(decision['accepted_word_orders'],[])
        self.assertFalse(decision['literal_verified'])
        for field,value in (('document_sha256','0'*64),('page',2)):
            foreign = copy.deepcopy(changed)
            foreign[field]=value
            with self.assertRaises(ValueError):
                decide(foreign,self.context,1,None,self.runtime,native_dimensions=dimensions)
        bad_render = copy.deepcopy(changed)
        bad_render['rendering']['crop_pdf_points'][0]+=1
        with self.assertRaises(ValueError):
            decide(bad_render,self.context,1,None,self.runtime,native_dimensions=dimensions)

    def test_i_nonempty_unresolved_native_is_held_before_any_ocr_inspection(self):
        raw = (REPO/'tests/fixtures/collectors/mg_two_pages.pdf').read_bytes()+b'\n% held-native '+uuid4().hex.encode()+b'\n'
        def unresolved(raw,page):
            candidate = extract_page(raw,page)
            candidate['issues'].append({'code':'synthetic_unresolved_native_span'})
            candidate['state']='unresolved'
            return candidate
        _,run_id,native_id = native_run(self.connection,self.client,raw,extractor=unresolved)
        before = self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(native_id,)).fetchone()[0]
        def forbidden(*args,**kwargs):
            raise AssertionError('Nonempty unresolved native must be held, not overwritten by OCR')
        result = recover(self.connection,self.client,run_id,1,ocr=forbidden,inspector=forbidden)
        self.assertEqual(result['status'],'held_native_review')
        self.assertEqual(self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(native_id,)).fetchone()[0],before)

    def test_j_wrong_fullpage_crop_and_dimensions_are_rejected_at_ocr_boundary(self):
        for mode in ('crop','dimensions','hidden_crop'):
            raw = self.raw+b'\n% source-geometry '+uuid4().hex.encode()+b'\n'
            _,run_id,_ = native_run(self.connection,self.client,raw)
            def invalid(raw,page,crop):
                result = ocr_page(raw,page,(180.0,130.0,450.0,165.0) if mode in ('crop','hidden_crop') else crop)
                if mode=='dimensions':
                    result['width']+=1
                if mode=='hidden_crop':
                    result['requested_crop']=[0.0,0.0,result['width'],result['height']]
                return result
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                recover(self.connection,self.client,run_id,1,ocr=invalid)
            self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_ocr_candidate WHERE content_digest=%s',(digest(raw),)).fetchone()[0],0)

    def test_k_source_revoked_during_ocr_cannot_publish_observations(self):
        source,alias,_ = native_run(self.connection,self.client,self.raw)
        crop = (140.0+self.offset,100.0,490.0,190.0)
        key = digest(canonical([self.content,1,list(crop),'tesseract-tsv',digest(canonical(self.runtime))]))
        def revoked(raw,page,requested):
            candidate = ocr_page(raw,page,requested)
            with connect() as other:
                revoke(other,source,'files',1,'Synthetic in-flight OCR source revocation')
            return candidate
        with self.assertRaises(StaleWork):
            recover(self.connection,self.client,alias,1,crop=crop,ocr=revoked)
        self.assertIsNone(self.connection.execute('SELECT 1 FROM public.dentro_iaia_ocr_candidate WHERE cache_key=%s',(key,)).fetchone())

    def test_f_global_alias_lease_coalesces_crop_ocr(self):
        _,alias,_ = native_run(self.connection,self.client,self.raw)
        crop = (170.0+self.offset,120.0,460.0,170.0)
        entered,release = threading.Event(),threading.Event()
        calls = []
        def delayed(raw,page,requested):
            calls.append((page,requested))
            entered.set()
            if not release.wait(8):
                raise TimeoutError('Synthetic delayed OCR boundary')
            return ocr_page(raw,page,requested)
        def worker():
            with connect() as connection:
                return recover(connection,storage(),self.run_id,1,crop=crop,ocr=delayed)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(worker)
            self.assertTrue(entered.wait(8))
            try:
                self.assertEqual(recover(self.connection,self.client,alias,1,crop=crop,ocr=delayed)['status'],'busy')
            finally:
                release.set()
            result = pending.result(timeout=15)
        self.assertEqual(len(calls),1)
        self.assertEqual(recover(self.connection,self.client,alias,1,crop=crop)['candidate_id'],result['candidate_id'])

    def test_g_expired_global_token_cannot_publish_observations(self):
        crop = (160.0+self.offset,115.0,470.0,175.0)
        key = digest(canonical([self.content,1,list(crop),'tesseract-tsv',digest(canonical(self.runtime))]))
        def expired(raw,page,requested):
            candidate = ocr_page(raw,page,requested)
            with connect() as other:
                other.execute("UPDATE public.dentro_iaia_native_execution_lease SET expires_at=clock_timestamp()-interval '1 second' WHERE cache_key=%s",(key,))
            return candidate
        with self.assertRaises(LeaseLost):
            recover(self.connection,self.client,self.run_id,1,crop=crop,ocr=expired)
        self.assertIsNone(self.connection.execute('SELECT 1 FROM public.dentro_iaia_ocr_candidate WHERE cache_key=%s',(key,)).fetchone())
        self.assertEqual(recover(self.connection,self.client,self.run_id,1,crop=crop)['status'],'observations_pending')

    def test_h_sql_failure_is_atomic_and_retry_reuses_exact_native_context(self):
        crop = (150.0+self.offset,110.0,480.0,180.0)
        with FailOCRWrite.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            with self.assertRaises(ConnectionError):
                recover(connection,self.client,self.run_id,1,crop=crop)
        result = recover(self.connection,self.client,self.run_id,1,crop=crop)
        self.assertEqual(result['status'],'observations_pending')
        self.assertEqual(self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(self.native_id,)).fetchone()[0],self.native_before)

    def test_l_expiry_after_candidate_insert_rolls_back_candidate_and_decision(self):
        crop = (130.0+self.offset,95.0,500.0,195.0)
        key = digest(canonical([self.content,1,list(crop),'tesseract-tsv',digest(canonical(self.runtime))]))
        with ExpireAfterOCRWrite.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            with self.assertRaises(LeaseLost):
                recover(connection,self.client,self.run_id,1,crop=crop)
        self.assertIsNone(self.connection.execute('SELECT 1 FROM public.dentro_iaia_ocr_candidate WHERE cache_key=%s',(key,)).fetchone())
        self.assertEqual(recover(self.connection,self.client,self.run_id,1,crop=crop)['status'],'observations_pending')

    def test_m_storage_failure_releases_the_claim_and_preserves_native(self):
        crop = (120.0+self.offset,90.0,510.0,200.0)
        key = digest(canonical([self.content,1,list(crop),'tesseract-tsv',digest(canonical(self.runtime))]))
        with patch.object(self.client,'read',side_effect=StorageError('Synthetic failed digest verification')):
            with self.assertRaises(StorageError):
                recover(self.connection,self.client,self.run_id,1,crop=crop)
        state,failure = self.connection.execute('SELECT state,last_failure FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s',(key,)).fetchone()
        self.assertEqual((state,failure['code']),('available','StorageError'))
        self.assertEqual(self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(self.native_id,)).fetchone()[0],self.native_before)

    def test_n_explicit_fullpage_and_default_share_one_candidate_and_execution(self):
        raw = self.raw+b'\n% canonical-full-page '+uuid4().hex.encode()+b'\n'
        _,run_id,_ = native_run(self.connection,self.client,raw)
        crop = (0,0,self.native_before['width'],self.native_before['height'])
        calls = []
        def actual(raw,page,requested):
            calls.append(requested)
            return ocr_page(raw,page,requested)
        first = recover(self.connection,self.client,run_id,1,crop=crop,ocr=actual)
        repeated = recover(self.connection,self.client,run_id,1,ocr=actual)
        self.assertEqual(calls,[None])
        self.assertEqual(first['candidate_id'],repeated['candidate_id'])
        self.assertEqual((repeated['new_candidate'],repeated['new_decision']),(0,0))
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_ocr_candidate WHERE content_digest=%s',(digest(raw),)).fetchone()[0],1)

    def test_o_high_precision_page_regions_cache_even_when_observations_match(self):
        page = PdfReader(io.BytesIO(self.raw)).pages[0]
        page.mediabox = RectangleObject([0,0,595.274123,841.914123])
        page.cropbox = RectangleObject([0,0,595.274123,841.914123])
        output,writer = io.BytesIO(),PdfWriter()
        writer.add_page(page)
        writer.add_metadata({'/Title':'Precision cache fixture '+uuid4().hex})
        writer.write(output)
        raw = output.getvalue()
        _,run_id,_ = native_run(self.connection,self.client,raw)
        observed = []
        def actual(raw,page,requested):
            candidate = ocr_page(raw,page,requested)
            observed.append(candidate)
            return candidate
        first = recover(self.connection,self.client,run_id,1,ocr=actual)
        crop = tuple(first['decision']['requested_crop'])
        second_key = digest(canonical([digest(raw),1,list(crop),'tesseract-tsv',digest(canonical(self.runtime))]))
        with ExpireAfterAliasWrite.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            with self.assertRaises(LeaseLost):
                recover(connection,self.client,run_id,1,crop=crop,ocr=actual)
        self.assertIsNone(self.connection.execute('SELECT 1 FROM public.dentro_iaia_ocr_request_alias WHERE cache_key=%s',(second_key,)).fetchone())
        second = recover(self.connection,self.client,run_id,1,crop=crop,ocr=actual)
        repeated = recover(self.connection,self.client,run_id,1,crop=crop,ocr=actual)
        self.assertEqual(observed[0],observed[1])
        self.assertEqual(observed[0],observed[2])
        self.assertEqual(len(observed),3)  # The expired uncommitted alias is one physical retry.
        self.assertEqual(first['candidate_id'],second['candidate_id'])
        self.assertEqual(second['candidate_id'],repeated['candidate_id'])
        self.assertEqual((repeated['new_candidate'],repeated['new_decision']),(0,0))
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_ocr_candidate WHERE content_digest=%s',(digest(raw),)).fetchone()[0],1)
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_ocr_request_alias WHERE candidate_id=%s',(first['candidate_id'],)).fetchone()[0],2)
        self.assertEqual(self.connection.execute('SELECT requested_crop FROM public.dentro_iaia_ocr_request_alias WHERE cache_key=%s',(second_key,)).fetchone()[0],list(crop))

    def test_p_historical_key_bound_payload_is_reused_without_a_canonical_copy(self):
        raw = self.raw+b'\n% historical-candidate '+uuid4().hex.encode()+b'\n'
        _,run_id,_ = native_run(self.connection,self.client,raw)
        candidate = ocr_page(raw,1)
        region = candidate['requested_crop']
        runtime_digest = digest(canonical(self.runtime))
        old_key = digest(canonical([digest(raw),1,region,'tesseract-tsv',runtime_digest]))
        historical_id = digest(canonical({'cache_key':old_key,'runtime':self.runtime,'candidate':candidate}))
        self.connection.execute('''INSERT INTO public.dentro_iaia_ocr_candidate
            (cache_key,candidate_id,content_digest,page,requested_crop,runtime_digest,runtime_identity,candidate)
            VALUES (%s,%s,%s,1,%s,%s,%s,%s)''',
            (old_key,historical_id,digest(raw),Jsonb(region),runtime_digest,Jsonb(self.runtime),Jsonb(candidate)))
        recovered = recover(self.connection,self.client,run_id,1)
        self.assertEqual((recovered['candidate_id'],recovered['new_candidate']),(historical_id,0))
        self.assertNotEqual(recovered['cache_key'],old_key)
        def forbidden(*args,**kwargs):
            raise AssertionError('Historical payload alias must bypass repeated OCR')
        repeated = recover(self.connection,self.client,run_id,1,ocr=forbidden)
        self.assertEqual((repeated['candidate_id'],repeated['new_alias']),(historical_id,0))
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_ocr_candidate WHERE content_digest=%s',(digest(raw),)).fetchone()[0],1)
        self.assertEqual(self.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(historical_id,)).fetchone()[0],candidate)

    def test_z_revoked_source_cannot_select_existing_observations(self):
        revoke(self.connection,self.source,'files',1,'Synthetic scan cached-selection revocation')
        with self.assertRaises(StaleWork):
            recover(self.connection,self.client,self.run_id,1)
        with self.assertRaises(StaleWork):
            words(self.connection,self.run_id,1,self.result['candidate_id'])


if __name__=='__main__':
    unittest.main()
