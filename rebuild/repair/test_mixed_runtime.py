"""Actual PG/S3/Poppler/Tesseract recovery; synthetic transport/TSV/verifier boundaries are explicit."""
from concurrent.futures import ThreadPoolExecutor
import copy
import io
import json
import math
import os
import selectors
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from PIL import Image,ImageDraw,ImageFont

from rebuild.extraction.cli import storage
from rebuild.extraction.queue import advance_policy,LeaseLost,StaleWork
from rebuild.extraction.queue import _context
from rebuild.core.encoding import canonical, digest
from rebuild.listings.routes import revoke
from rebuild.institutions.sync import connect
from rebuild.migrations.migrate import apply,load_migrations
from rebuild.native.ocr import ocr_page,FIELDS
from rebuild.native.uncovered import ocr_uncovered
from rebuild.native.test_images import synthetic_mixed
from rebuild.native.test_uncovered import mixed_vector_fixture
from rebuild.repair.test_header_runtime import retained_run,REPO
from rebuild.repair.test_verification_runtime import FixtureProvider
from rebuild.repair.mixed import recover_region,pending_regions,resume_region
from rebuild.repair.mixed_read import read_region
from rebuild.repair.mixed_policy import observations
from rebuild.repair.verification_plan import regions
from rebuild.repair.verification_store import verify_page
from rebuild.repair.verification_read import evidence
from rebuild.repair.verification_union import combine
from rebuild.repair.scan import recover as recover_scan


def isolated_bytes(raw):
    return raw+b'\n% explicit-synthetic-d34-'+uuid4().hex.encode()+b'\n'


class InterruptRegion(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        result=super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_mixed_region_decision') and args[0][7]=='observations_pending':
            raise ConnectionError('Explicit mixed SQL publication interruption')
        return result


class ExpireRegion(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        result=super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_ocr_request_alias'):
            self.mixed_key=args[0][0]
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_mixed_region_decision') and args[0][7]=='observations_pending':
            super().execute("UPDATE public.dentro_iaia_native_execution_lease SET expires_at=clock_timestamp()-interval '1 second' WHERE cache_key=%s",(self.mixed_key,))
        return result


class MixedRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection,cls.storage=connect(),storage()
        apply(cls.connection,'iaia',load_migrations(REPO/'rebuild/migrations/iaia'))
        cls.raw=isolated_bytes(mixed_vector_fixture())
        cls.source,cls.run_id,_,_=retained_run(cls.connection,cls.storage,cls.raw,'mixed-vector',[1])
        cls.native_id,cls.native=cls.connection.execute('''SELECT c.candidate_id,c.candidate FROM public.dentro_iaia_native_page_work w
            JOIN public.dentro_iaia_native_decision d ON d.decision_id=w.decision_id
            JOIN public.dentro_iaia_native_candidate c ON c.candidate_id=d.candidate_id WHERE w.run_id=%s''',(cls.run_id,)).fetchone()
        cls.before=copy.deepcopy(cls.native)
        cls.calls=0
        def converted(*args):
            cls.calls+=1
            return ocr_uncovered(*args)
        cls.full=(0,0,595.32,841.92)
        cls.result=recover_region(cls.connection,cls.storage,cls.run_id,1,'uncovered',cls.full,uncovered=converted)
        cls.bitmap_raw=isolated_bytes(synthetic_mixed())
        cls.bitmap_source,cls.bitmap_run,_,_=retained_run(cls.connection,cls.storage,cls.bitmap_raw,'mixed-bitmap',[1])
        cls.image=recover_region(cls.connection,cls.storage,cls.bitmap_run,1,'image',(80,380,470,460),placement=0)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def body_count(self):
        return self.connection.execute('SELECT count(*) FROM public.dentro_iaia_ocr_candidate WHERE content_digest=%s',(digest(self.raw),)).fetchone()[0]

    def test_a_actual_vector_and_image_observations_preserve_native_and_never_approve_text(self):
        value=read_region(self.connection,self.run_id,1,self.result['region_id'],limit=200)
        self.assertEqual(self.calls,1)
        self.assertNotEqual(value['original_render_sha256'],value['render_sha256'])
        self.assertTrue(value['derivation']['uncertainties'])
        self.assertIn('CONCURSO',[w['text'] for w in value['items']])
        bitmap=read_region(self.connection,self.bitmap_run,1,self.image['region_id'])
        self.assertIn('2468',[w['text'] for w in bitmap['items']])
        self.assertEqual(self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(self.native_id,)).fetchone()[0],self.before)
        self.assertFalse(value['literal_verified'])
        self.assertFalse(value['page_completeness'])
        self.assertEqual(apply(self.connection,'iaia',load_migrations(REPO/'rebuild/migrations/iaia')),0)

    def test_b_replay_has_zero_producer_and_no_new_payload_or_decision(self):
        def forbidden(*args):
            raise AssertionError('Replay repeated heavy CPU work')
        result=recover_region(self.connection,self.storage,self.run_id,1,'uncovered',self.full,uncovered=forbidden,image_inspector=forbidden)
        self.assertEqual((result['new_candidate'],result['new_alias'],result['new_decision'],result['new_region']),(0,0,0,0))
        self.assertEqual(result['region_id'],self.result['region_id'])
        result=recover_region(self.connection,self.storage,self.bitmap_run,1,'image',(80,380,470,460),placement=0,ocr=forbidden,image_inspector=forbidden)
        self.assertEqual(result['new_candidate'],0)

    def test_c_native_overlap_and_unmapped_image_requests_stay_durably_held(self):
        native=self.connection.execute('''SELECT c.candidate FROM public.dentro_iaia_native_page_work w
            JOIN public.dentro_iaia_native_decision d ON d.decision_id=w.decision_id
            JOIN public.dentro_iaia_native_candidate c ON c.candidate_id=d.candidate_id WHERE w.run_id=%s''',(self.bitmap_run,)).fetchone()[0]
        result=recover_region(self.connection,self.storage,self.bitmap_run,1,'image',tuple(native['words'][0]['bbox']),placement=0)
        self.assertEqual(result['status'],'held')
        self.assertIn('successful_native_overlap',result['plan']['region']['reasons'])
        missing=recover_region(self.connection,self.storage,self.bitmap_run,1,'image',(80,380,470,460),placement=1)
        self.assertEqual(missing['plan']['reason'],'no_such_image_placement')
        self.assertEqual(read_region(self.connection,self.bitmap_run,1,missing['region_id'])['region']['status'],'held')

    def test_d_concurrent_source_aliases_share_one_physical_execution(self):
        _,alias,_,_=retained_run(self.connection,self.storage,self.raw,'concurrent-alias',[1])
        started,release=threading.Event(),threading.Event()
        calls=[]
        def converted(*args):
            calls.append(1)
            started.set()
            if not release.wait(10):
                raise TimeoutError('Concurrent alias test timed out')
            return ocr_uncovered(*args)
        crop=(30,120,560,700)
        def first():
            with connect() as connection:
                return recover_region(connection,self.storage,self.run_id,1,'uncovered',crop,uncovered=converted)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending=pool.submit(first)
            self.assertTrue(started.wait(10))
            try:
                busy=recover_region(self.connection,self.storage,alias,1,'uncovered',crop,uncovered=converted)
                self.assertEqual(busy['status'],'busy')
            finally:
                release.set()
            # The actual OCR subprocess can use its full 90-second crop budget.
            result=pending.result(timeout=100)
        replay=recover_region(self.connection,self.storage,alias,1,'uncovered',crop,uncovered=converted)
        self.assertEqual((len(calls),replay['new_candidate']),(1,0))
        self.assertEqual(replay['candidate_id'],result['candidate_id'])

    def test_e_independent_failure_exhaustion_does_not_erase_success_or_repeat_it(self):
        calls=[]
        def failed(*args):
            calls.append(1)
            raise OSError('Explicit failing OCR I/O boundary')
        crop=(60,100,540,450)
        intent=None
        for attempt in range(3):
            with self.assertRaises(OSError):
                recover_region(self.connection,self.storage,self.run_id,1,'uncovered',crop,uncovered=failed)
            if attempt==0:
                intent=next(r['intent_id'] for r in pending_regions(self.connection,self.run_id,limit=64)['requests'] if r['request']['crop']==list(crop))
        self.assertNotIn(intent,[r['intent_id'] for r in pending_regions(self.connection,self.run_id,limit=64)['requests']])
        def forbidden(*args):
            raise AssertionError('Exhausted intent repeated heavy work')
        self.assertEqual(resume_region(self.connection,self.storage,intent,uncovered=forbidden,image_inspector=forbidden,inspector=forbidden)['status'],'exhausted')
        result=recover_region(self.connection,self.storage,self.run_id,1,'uncovered',crop,uncovered=failed)
        self.assertEqual((result['status'],len(calls),result['lifetime_attempts']),('exhausted',3,3))
        self.assertEqual(read_region(self.connection,self.run_id,1,result['region_id'])['region']['failure']['execution_state'],'exhausted')
        self.assertEqual(recover_region(self.connection,self.storage,self.run_id,1,'uncovered',self.full,uncovered=failed)['new_region'],0)
        changed=self.connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state='available',attempts=0,
            operator_retries=operator_retries+1,last_retry_reason='Explicit test-only trusted reset',lease_token=NULL,expires_at=NULL
            WHERE cache_key=%s AND state='exhausted' AND lifetime_attempts=3''',(result['cache_key'],)).rowcount
        self.assertEqual(changed,1)
        self.assertIn(intent,[r['intent_id'] for r in pending_regions(self.connection,self.run_id,limit=64)['requests']])
        with self.assertRaises(OSError):
            resume_region(self.connection,self.storage,intent,uncovered=failed)
        self.assertEqual(len(calls),4)

    def test_f_sql_interruption_and_late_expiry_publish_no_candidate_alias_or_observation(self):
        for index,kind in enumerate((InterruptRegion,ExpireRegion)):
            before=self.body_count()
            with kind.connect(os.environ['DATABASE_DSN'],autocommit=True,password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
                with self.assertRaises((ConnectionError,LeaseLost)):
                    recover_region(connection,self.storage,self.run_id,1,'uncovered',(50+index,150,550,680))
            self.assertEqual(self.body_count(),before)

    def test_g_partial_tokens_and_overlap_are_retained_but_not_joined_or_verified(self):
        launches=[]
        original=subprocess.Popen
        def launch(command,*args,**kwargs):
            if command[0].endswith('/tesseract') and command[-1]=='tsv':
                header='\t'.join(FIELDS)+'\n'
                tokens=[('GOOD',10),('x'*513,40),('KEPT',70)]
                rows=['5\t1\t1\t1\t1\t1\t'+str(x)+'\t30\t20\t12\t90\t'+text for text,x in tokens]
                data=(header+'\n'.join(rows)+'\n').encode()
                launches.append(data)
                command=[sys.executable,'-c','import sys;sys.stdout.buffer.write('+repr(data)+')']
            return original(command,*args,**kwargs)
        with patch('rebuild.native.adapter.subprocess.Popen',side_effect=launch):
            result=recover_region(self.connection,self.storage,self.run_id,1,'uncovered',(45,145,545,675))
        candidate=self.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(result['candidate_id'],)).fetchone()[0]
        self.assertEqual(candidate['word_source_orders'],[0,2])
        self.assertEqual([w['text'] for w in candidate['words']],['GOOD','KEPT'])
        held=read_region(self.connection,self.run_id,1,result['region_id'],held_tokens=True)
        self.assertEqual(held['items'][0]['source_order'],1)
        self.assertEqual(held['items'][0]['text_sha256'],digest(b'x'*513))
        self.assertEqual(len(regions(candidate)['regions']),2)
        provider=FixtureProvider(candidate,'explicit-synthetic-d34-'+uuid4().hex)
        self.assertEqual(verify_page(self.connection,self.storage,self.run_id,1,result['candidate_id'],provider=provider)['status'],'native_bypass')
        verified=verify_page(self.connection,self.storage,self.run_id,1,result['candidate_id'],provider=provider,region_decision_id=result['region_id'])
        self.assertEqual(len(provider.calls),2)
        self.assertTrue(all(r['current']['state']=='supported' for r in verified['regions']))
        retained=evidence(self.connection,self.run_id,1,result['candidate_id'],verified['regions'][0]['decision_id'],region_decision_id=result['region_id'])
        self.assertTrue(retained['current']['span_fully_supported'])
        masked={**candidate,'excluded_word_orders':[0]}
        plan=regions(masked)
        self.assertEqual(plan['regions'][0]['state'],'held_native_overlap')
        combined=combine(candidate['words'],[{'supported':[{'word':0,'start':0,'end':4}],'disputed':[],'pending':[]}],excluded_word_orders=[0])
        self.assertFalse(combined['supported'])

    def test_h_source_revocation_during_cpu_work_cannot_publish_or_authorize_cache(self):
        source,run_id,_,_=retained_run(self.connection,self.storage,self.raw,'revoked-during-work',[1])
        before=self.body_count()
        def converted(*args):
            value=ocr_uncovered(*args)
            revoke(self.connection,source,'files',1,'Explicit mixed recovery source withdrawal')
            return value
        with self.assertRaises(StaleWork):
            recover_region(self.connection,self.storage,run_id,1,'uncovered',(55,155,545,675),uncovered=converted)
        self.assertEqual(self.body_count(),before)
        with self.assertRaises(StaleWork):
            read_region(self.connection,run_id,1,self.result['region_id'])

    def test_i_actual_candidate_missing_mask_uncertainty_wrong_crop_or_native_context_is_rejected(self):
        candidate=self.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(self.result['candidate_id'],)).fetchone()[0]
        context=_context(self.connection,self.run_id)
        refs=list(range(len(self.native['words'])))
        for field in ('uncertainties','masks'):
            changed=copy.deepcopy(candidate)
            changed['derivation'][field]=[]
            with self.subTest(field=field),self.assertRaises(ValueError):
                observations(changed,context,1,self.full,candidate['ocr_profile'],self.native,refs,'uncovered')
        for field,value in (('native_candidate_sha256','0'*64),('original_render_sha256','bad')):
            changed={**candidate,field:value}
            with self.subTest(field=field),self.assertRaises(ValueError):
                observations(changed,context,1,self.full,candidate['ocr_profile'],self.native,refs,'uncovered')
        with self.assertRaises(ValueError):
            observations(candidate,context,1,(0,0,500,500),candidate['ocr_profile'],self.native,refs,'uncovered')

    def test_j_actual_tsv_native_overlap_is_retained_and_provider_never_receives_it(self):
        original=subprocess.Popen
        box=self.native['words'][0]['bbox']
        left,top=math.floor(box[0]/.36),math.floor(box[1]/.36)
        width,height=math.ceil(box[2]/.36)-left,math.ceil(box[3]/.36)-top
        data=('\t'.join(FIELDS)+'\n5\t1\t1\t1\t1\t1\t150\t500\t25\t12\t90\tGOOD\n'
              +f'5\t1\t1\t1\t1\t2\t{left}\t{top}\t{width}\t{height}\t90\tRESIDUAL\n').encode()
        def launch(command,*args,**kwargs):
            if command[0].endswith('/tesseract') and command[-1]=='tsv':
                command=[sys.executable,'-c','import sys;sys.stdout.buffer.write('+repr(data)+')']
            return original(command,*args,**kwargs)
        with patch('rebuild.native.adapter.subprocess.Popen',side_effect=launch):
            result=recover_region(self.connection,self.storage,self.run_id,1,'uncovered',(0,0,595.32,841.90))
        read=read_region(self.connection,self.run_id,1,result['region_id'])
        self.assertEqual(read['excluded_word_orders'],[1])
        candidate=self.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(result['candidate_id'],)).fetchone()[0]
        provider=FixtureProvider(candidate,'explicit-synthetic-overlap-'+uuid4().hex)
        verified=verify_page(self.connection,self.storage,self.run_id,1,result['candidate_id'],provider=provider,region_decision_id=result['region_id'])
        self.assertEqual(len(provider.calls),1)
        self.assertEqual(verified['regions'][-1]['status'],'held_native_overlap')

    def test_k_killed_worker_leaves_discoverable_intent_and_fresh_worker_resumes_without_crop(self):
        crop=(25,125,525,625)
        code=('import time\nfrom rebuild.listings.runner import connect\nfrom rebuild.extraction.cli import storage\n'
              'from rebuild.repair.mixed import recover_region\n'
              'def wait_after_claim(*args):\n print("CLAIM_COMMITTED",flush=True)\n while True: time.sleep(1)\n'
              f'with connect() as c: recover_region(c,storage(),{self.run_id!r},1,"uncovered",{crop!r},uncovered=wait_after_claim)\n')
        process=subprocess.Popen([sys.executable,'-B','-c',code],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            with selectors.DefaultSelector() as selected:
                selected.register(process.stdout,selectors.EVENT_READ)
                self.assertTrue(selected.select(15),'Child did not reach the committed-claim boundary')
            self.assertEqual(process.stdout.readline().strip(),'CLAIM_COMMITTED')
            process.kill()
            process.communicate(timeout=5)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)
        with connect() as fresh:
            found=pending_regions(fresh,self.run_id,limit=64)
            intent=next(row['intent_id'] for row in found['requests'] if row['request']['crop']==list(crop))
            busy=resume_region(fresh,self.storage,intent)
            self.assertEqual(busy['status'],'busy')
            # Advance only this test-owned lease clock at the actual SQL boundary.
            fresh.execute("UPDATE public.dentro_iaia_native_execution_lease SET expires_at=clock_timestamp()-interval '1 second' WHERE cache_key=%s",(busy['cache_key'],))
            result=resume_region(fresh,self.storage,intent)
            self.assertEqual(result['status'],'observations_pending')
            self.assertNotIn(intent,[row['intent_id'] for row in pending_regions(fresh,self.run_id,limit=64)['requests']])
        def forbidden(*args):
            raise AssertionError('Independent committed crop was repeated after worker death')
        self.assertEqual(recover_region(self.connection,self.storage,self.run_id,1,'uncovered',self.full,uncovered=forbidden)['new_region'],0)

    def test_l_scan_and_image_fullpage_requests_share_normalized_physical_work_and_payload(self):
        image=Image.new('RGB',(300,300),'white')
        ImageDraw.Draw(image).text((25,140),'COPIA 2468',fill='black',font=ImageFont.load_default(size=24))
        output=io.BytesIO()
        image.save(output,format='PDF',resolution=72)
        raw=isolated_bytes(output.getvalue())
        _,run_id,_,_=retained_run(self.connection,self.storage,raw,'scan-image-shared',[1])
        calls=[]
        def converted(*args):
            calls.append(1)
            return ocr_page(*args)
        scan=recover_scan(self.connection,self.storage,run_id,1,ocr=converted)
        mixed=recover_region(self.connection,self.storage,run_id,1,'image',(0,0,300,300),placement=0,ocr=converted)
        self.assertEqual(len(calls),1)
        self.assertEqual((mixed['candidate_id'],mixed['cache_key']),(scan['candidate_id'],scan['cache_key']))
        self.assertEqual((mixed['new_candidate'],mixed['new_alias']),(0,0))

    def test_m_image_planning_failure_is_durable_and_does_not_repeat_or_erase_success(self):
        calls=[]
        def failed(*args):
            calls.append(1)
            raise OSError('Explicit image inspection I/O failure')
        crop=(85,375,475,465)
        first=recover_region(self.connection,self.storage,self.bitmap_run,1,'image',crop,placement=0,image_inspector=failed)
        second=recover_region(self.connection,self.storage,self.bitmap_run,1,'image',crop,placement=0,image_inspector=failed)
        self.assertEqual((first['status'],second['status'],len(calls)),('held','held',1))
        self.assertEqual(read_region(self.connection,self.bitmap_run,1,first['region_id'])['region']['plan']['reason'],'image_planning_boundary_unresolved')
        self.assertEqual(read_region(self.connection,self.bitmap_run,1,self.image['region_id'])['region']['status'],'observations_pending')
        fallback=recover_region(self.connection,self.storage,self.bitmap_run,1,'uncovered',crop,image_inspector=failed)
        self.assertEqual((fallback['status'],len(calls)),('observations_pending',1))
        self.assertTrue(read_region(self.connection,self.bitmap_run,1,fallback['region_id'])['native_preserved'])

    def test_n_mutating_producer_cannot_replace_bound_native_input(self):
        before=self.body_count()
        def changed(raw,page,native,refs,crop):
            candidate=ocr_uncovered(raw,page,native,refs,crop)
            native['words'][0]['text']='MUTATED SYNTHETIC INPUT'
            candidate['native_candidate_sha256']=digest(canonical(native))
            return candidate
        with self.assertRaisesRegex(ValueError,'changed the exact native'):
            recover_region(self.connection,self.storage,self.run_id,1,'uncovered',(58,158,548,678),uncovered=changed)
        self.assertEqual(self.body_count(),before)
        self.assertEqual(self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(self.native_id,)).fetchone()[0],self.before)

    def test_x_cli_reads_exact_mixed_decision_and_rejects_foreign_region(self):
        command=[sys.executable,'-B','-m','rebuild.repair.verification_cli','read',
                 '--run',self.run_id,'--page','1','--ocr',self.result['candidate_id'],'--limit','1']
        before=self.body_count()
        result=subprocess.run(command+['--region',self.result['region_id']],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        value=json.loads(result.stdout)
        self.assertEqual(value['limit'],1)
        self.assertLessEqual(len(value['decisions']),1)
        self.assertTrue(value['support_requires_current_union'])
        self.assertFalse(value['page_approval'])
        self.assertFalse(value['fact_approval'])
        for suffix in ([],['--region',self.image['region_id']]):
            rejected=subprocess.run(command+suffix,capture_output=True,text=True,timeout=20)
            self.assertNotEqual(rejected.returncode,0)
            self.assertEqual(rejected.stdout,'')
        self.assertEqual(self.body_count(),before)

    def test_y_policy_change_during_cpu_work_cannot_publish(self):
        def converted(*args):
            value=ocr_uncovered(*args)
            current=self.connection.execute('SELECT max(revision) FROM public.dentro_iaia_native_policy').fetchone()[0]
            advance_policy(self.connection,current,'Explicit mixed recovery policy withdrawal test')
            return value
        before=self.body_count()
        with self.assertRaises(StaleWork):
            recover_region(self.connection,self.storage,self.run_id,1,'uncovered',(56,156,546,676),uncovered=converted)
        self.assertEqual(self.body_count(),before)
        with self.assertRaises(StaleWork):
            read_region(self.connection,self.run_id,1,self.result['region_id'])

    def test_z_new_policy_reuses_ocr_payload_without_heavy_work(self):
        _,run_id,_,_=retained_run(self.connection,self.storage,self.raw,'new-policy',[1])
        def forbidden(*args):
            raise AssertionError('Policy requalification repeated OCR')
        result=recover_region(self.connection,self.storage,run_id,1,'uncovered',self.full,uncovered=forbidden)
        self.assertEqual(result['new_candidate'],0)
        self.assertEqual(result['candidate_id'],self.result['candidate_id'])
        self.assertTrue(read_region(self.connection,run_id,1,result['region_id'])['native_preserved'])


if __name__=='__main__':
    unittest.main()
