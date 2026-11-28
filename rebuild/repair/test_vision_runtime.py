"""Actual CPU/PG readiness metadata; no vision inference or runtime admission is exercised."""
import copy
import json
import math
import os
from pathlib import Path
import selectors
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg

from rebuild.extraction.cli import storage
from rebuild.extraction.queue import StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.listings.routes import revoke
from rebuild.institutions.sync import connect
from rebuild.migrations.migrate import apply,load_migrations
from rebuild.native.ocr import ocr_page,FIELDS
from rebuild.native.pixel_vision import PixelVisionProvider
from rebuild.native.test_pixel_vision import PINS
from rebuild.native.test_uncovered import mixed_vector_fixture,long_native_fixture
from rebuild.publishers.publisher import extract_page
from rebuild.repair.scan import recover
from rebuild.repair.mixed import recover_region
from rebuild.repair.test_scan_runtime import native_run,REPO
from rebuild.repair.test_header_runtime import retained_run
from rebuild.repair.test_native_copy import reviewed,direct_native_run
from rebuild.repair.native_copy_store import qualify as qualify_copy,apply_copy
from rebuild.repair.header_store import qualify_headers
from rebuild.repair.verification_store import advance_policy
from rebuild.repair.vision_store import assess_gap,read_assessment,request_pixel,read_pixel,pending_pixels


class MetadataProvider:
    def __init__(self,keep_alive=60):
        self.base=PixelVisionProvider('http://127.0.0.1:9',PINS,admitted=False,keep_alive_seconds=keep_alive)
        self.calls=0

    def profile(self):
        self.calls+=1
        return self.base.profile()

    def transcribe(self,*args):
        raise AssertionError('D4-A must never invoke a model or gateway')


def literal(ocr_id,start,end,region=None):
    return {'kind':'ocr_words','ocr_candidate_id':ocr_id,'mixed_region_id':region,'start_word':start,'end_word':end}


def empty_ocr(raw,page,crop):
    original=subprocess.Popen
    def launch(command,*args,**kwargs):
        if command[0].endswith('/tesseract') and command[-1]=='tsv':
            data=('\t'.join(FIELDS)+'\n').encode()
            command=[sys.executable,'-c','import sys;sys.stdout.buffer.write('+repr(data)+')']
        return original(command,*args,**kwargs)
    with patch('rebuild.native.adapter.subprocess.Popen',side_effect=launch):
        return ocr_page(raw,page,crop)


class PauseIntent(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        result=super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_vision_pixel_intent'):
            import time
            print('UNCOMMITTED_INTENT',flush=True)
            while True:time.sleep(1)
        return result


class OpposedNativeRead(psycopg.Connection):
    """Inject differing native-literal evidence at the SQL read boundary, never in pure policy code."""
    reads=0
    def execute(self,query,*args,**kwargs):
        result=super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith("SELECT word->>'text' FROM public.dentro_iaia_native_candidate"):
            rows=result.fetchall()
            self.reads+=1
            if self.reads%2==0:
                rows[0]=('19ª',)
            class ReadRows:
                def fetchall(self):return rows
            return ReadRows()
        return result


class VisionReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection,cls.storage=connect(),storage()
        apply(cls.connection,'iaia',load_migrations(REPO/'rebuild/migrations/iaia'))
        cls.raw=(REPO/'tests/fixtures/collectors/scanned_official_act.pdf').read_bytes()+b'\n% d4-a-synthetic '+uuid4().hex.encode()+b'\n'
        cls.source,cls.run_id,_=native_run(cls.connection,cls.storage,cls.raw)
        cls.ocr=recover(cls.connection,cls.storage,cls.run_id,1)['candidate_id']
        cls.words=cls.connection.execute('SELECT candidate->\'words\' FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(cls.ocr,)).fetchone()[0]
        cls.provider=MetadataProvider()
        cls.gap=literal(cls.ocr,0,2)
        cls.assessed=assess_gap(cls.connection,cls.run_id,1,cls.gap)
        cls.intent=request_pixel(cls.connection,cls.assessed['assessment_id'],provider=cls.provider)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def qualify_counterpart(self):
        raw=(REPO/'tests/fixtures/collectors/dou_20260601_s3_p162.pdf').read_bytes()
        source,run_id,native=direct_native_run(self.connection,self.storage,raw,extract_page(raw))
        candidate=self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(native,)).fetchone()[0]
        scan=self.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(self.ocr,)).fetchone()[0]
        qualified=qualify_copy(self.connection,self.run_id,1,self.ocr,run_id,1,reviewed(scan,candidate))
        return source,qualified['qualification_id']

    def test_a_ordinary_scan_is_ready_without_human_or_docling_and_never_dispatches(self):
        self.assertEqual(self.assessed['state'],'literal_unresolved')
        self.assertEqual(self.assessed['deterministic_refs']['current_counterpart_qualification_ids'],[])
        self.assertFalse(self.intent['dispatch_authorized'])
        self.assertEqual(self.intent['input']['word_orders'],[0,1])
        self.assertNotIn('text',self.intent['input'])
        self.assertEqual(assess_gap(self.connection,self.run_id,1,self.gap)['new_assessment'],0)
        self.assertEqual(request_pixel(self.connection,self.assessed['assessment_id'],provider=self.provider)['new_intent'],0)
        self.assertEqual(apply(self.connection,'iaia',load_migrations(REPO/'rebuild/migrations/iaia')),0)

    def test_b_preferred_native_covers_only_mapped_act_words_and_preserves_ocr_dispute(self):
        _,qualification_id=self.qualify_counterpart()
        first=apply_copy(self.connection,qualification_id,max_regions=16)
        apply_copy(self.connection,qualification_id,after_word=first['next_word'],max_regions=16)
        value=assess_gap(self.connection,self.run_id,1,literal(self.ocr,154,155))
        self.assertEqual(value['state'],'deterministic_supported')
        self.assertEqual(value['preferred_native']['proof_kind'],'official_native_counterpart')
        self.assertEqual(value['original_ocr_union']['state'],'disputed')
        self.assertEqual(self.words[154]['text'],'18º')
        before=self.provider.calls
        self.assertIsNone(request_pixel(self.connection,value['assessment_id'],provider=self.provider)['intent_id'])
        self.assertEqual(self.provider.calls,before)
        outside=assess_gap(self.connection,self.run_id,1,self.gap)
        self.assertEqual(outside['state'],'literal_unresolved')
        self.assertEqual(outside['assessment_id'],self.assessed['assessment_id'])

    def test_c_aliases_share_physical_input_identity_and_reads_do_no_network_render_or_model(self):
        _,alias,_=native_run(self.connection,self.storage,self.raw)
        ocr=recover(self.connection,self.storage,alias,1)['candidate_id']
        value=assess_gap(self.connection,alias,1,literal(ocr,0,2))
        other=request_pixel(self.connection,value['assessment_id'],provider=self.provider)
        self.assertNotEqual(other['intent_id'],self.intent['intent_id'])
        self.assertEqual(other['physical_key'],self.intent['physical_key'])
        original=subprocess.Popen
        def no_render(command,*args,**kwargs):
            if command[0].endswith('/pdftoppm') and '-v' not in command:
                raise AssertionError('Metadata read rendered pixels')
            return original(command,*args,**kwargs)
        with patch('http.client.HTTPConnection.request',side_effect=AssertionError('Metadata contacted gateway')),patch('rebuild.native.adapter.subprocess.Popen',side_effect=no_render):
            self.assertFalse(read_pixel(self.connection,self.intent['intent_id'])['dispatch_authorized'])
            self.assertEqual(read_assessment(self.connection,self.assessed['assessment_id'])['state'],'literal_unresolved')
            found=pending_pixels(self.connection,self.run_id,self.intent['input']['profile_digest'],limit=1)
        self.assertTrue(found['requests'])
        self.assertTrue(found['readiness_requires_refresh'])

    def test_bz_equivalent_native_mirrors_coalesce_but_opposed_current_literals_stay_pending(self):
        raw=(REPO/'tests/fixtures/collectors/dou_20260601_s3_p162.pdf').read_bytes()
        _,copy_run,native_id=direct_native_run(self.connection,self.storage,raw,extract_page(raw))
        native=self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(native_id,)).fetchone()[0]
        scan=self.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(self.ocr,)).fetchone()[0]
        qualify_copy(self.connection,self.run_id,1,self.ocr,copy_run,1,reviewed(scan,native))
        mirrors=assess_gap(self.connection,self.run_id,1,literal(self.ocr,154,155))
        self.assertEqual(mirrors['state'],'deterministic_supported')
        self.assertEqual(len(mirrors['preferred_native_alternatives']),2)
        self.assertEqual(len({s['literal_sha256'] for s in mirrors['preferred_native_alternatives']}),1)
        with OpposedNativeRead.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            conflict=assess_gap(connection,self.run_id,1,literal(self.ocr,154,155))
        self.assertEqual((conflict['state'],conflict['reason']),('engineering_pending','conflicting_current_native_literals'))
        self.assertIsNone(conflict['preferred_native'])
        self.assertEqual(len({s['literal_sha256'] for s in conflict['preferred_native_alternatives']}),2)
        self.assertEqual(len(conflict['deterministic_refs']['current_counterpart_qualification_ids']),2)

    def test_d_empty_ocr_uses_physical_crop_with_no_invented_words_and_a4_needs_bounded_crop(self):
        crop=(20,50,220,200)
        result=recover(self.connection,self.storage,self.run_id,1,crop=crop,ocr=empty_ocr)
        gap={'kind':'ocr_region','ocr_candidate_id':result['candidate_id'],'mixed_region_id':None,'crop':list(crop)}
        small=assess_gap(self.connection,self.run_id,1,gap)
        self.assertEqual((small['state'],small['word_orders']),('literal_unresolved',[]))
        intent=request_pixel(self.connection,small['assessment_id'],provider=self.provider)
        self.assertEqual(intent['input']['target'],list(crop))
        equivalent=assess_gap(self.connection,self.run_id,1,{**gap,'crop':[float(point) for point in crop]})
        alias=request_pixel(self.connection,equivalent['assessment_id'],provider=self.provider)
        self.assertEqual(alias['physical_key'],intent['physical_key'])
        _,run_id,_=native_run(self.connection,self.storage,self.raw+b'\n% second-empty-full '+uuid4().hex.encode()+b'\n')
        full=recover(self.connection,self.storage,run_id,1,ocr=empty_ocr)
        observed=self.connection.execute('SELECT candidate->\'requested_crop\' FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(full['candidate_id'],)).fetchone()[0]
        large=assess_gap(self.connection,run_id,1,{'kind':'ocr_region','ocr_candidate_id':full['candidate_id'],'mixed_region_id':None,'crop':observed})
        self.assertEqual((large['state'],large['reason']),('engineering_pending','needs_bounded_crop'))
        self.assertFalse(large['word_orders'])
        with self.assertRaises(ValueError):
            assess_gap(self.connection,self.run_id,1,{'kind':'ocr_region','ocr_candidate_id':result['candidate_id'],'mixed_region_id':None,'crop':[21,50,220,200]})

    def test_e_mixed_body_ignores_unrelated_header_masks_but_selected_overlap_is_structural(self):
        raw=mixed_vector_fixture()+b'\n% d4-a-mixed '+uuid4().hex.encode()+b'\n'
        _,run_id,_,_=retained_run(self.connection,self.storage,raw,'vision-mixed',[1])
        recovered=recover_region(self.connection,self.storage,run_id,1,'uncovered',(0,0,595.32,841.92))
        candidate=self.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(recovered['candidate_id'],)).fetchone()[0]
        order=next(w['order'] for w in candidate['words'] if w['text']=='CONCURSO')
        clean=assess_gap(self.connection,run_id,1,literal(recovered['candidate_id'],order,order+1,recovered['region_id']))
        self.assertTrue(candidate['derivation']['masks'])
        self.assertEqual(clean['state'],'literal_unresolved')
        native=self.connection.execute('''SELECT c.candidate FROM public.dentro_iaia_native_page_work w
            JOIN public.dentro_iaia_native_decision d ON d.decision_id=w.decision_id
            JOIN public.dentro_iaia_native_candidate c ON c.candidate_id=d.candidate_id WHERE w.run_id=%s''',(run_id,)).fetchone()[0]
        box=native['words'][0]['bbox']
        x,y=math.floor(box[0]/.36),math.floor(box[1]/.36)
        data=('\t'.join(FIELDS)+f'\n5\t1\t1\t1\t1\t1\t{x}\t{y}\t{math.ceil(box[2]/.36)-x}\t{math.ceil(box[3]/.36)-y}\t90\tRESIDUAL\n').encode()
        original=subprocess.Popen
        def launch(command,*args,**kwargs):
            if command[0].endswith('/tesseract') and command[-1]=='tsv':
                command=[sys.executable,'-c','import sys;sys.stdout.buffer.write('+repr(data)+')']
            return original(command,*args,**kwargs)
        with patch('rebuild.native.adapter.subprocess.Popen',side_effect=launch):
            overlap=recover_region(self.connection,self.storage,run_id,1,'uncovered',(0,0,595.32,841.90))
        held=assess_gap(self.connection,run_id,1,literal(overlap['candidate_id'],0,1,overlap['region_id']))
        self.assertEqual(held['state'],'structural_pending')

    def test_f_current_header_and_pending_cell_ownership_do_not_request_literal_vision(self):
        raw=(REPO/'tests/fixtures/collectors/emater_2026_base.pdf').read_bytes()
        _,run_id,_,_=retained_run(self.connection,self.storage,raw,'vision-emater',[2,3])
        def forbidden(*args,**kwargs):
            raise AssertionError('Existing deterministic layout cache was not reused')
        headers=qualify_headers(self.connection,self.storage,run_id,2,models_root=Path(os.environ['LAYOUT_MODELS_ROOT']),
            models_manifest=json.loads(Path(os.environ['LAYOUT_MODELS_MANIFEST']).read_bytes()),converter=forbidden)
        header=assess_gap(self.connection,run_id,2,{'kind':'header','header_id':headers['header_id']})
        self.assertEqual(header['state'],'structural_pending')
        qualification=headers['proof']['left_qualification_id']
        proof=self.connection.execute('SELECT proof FROM public.dentro_iaia_layout_qualification WHERE decision_id=%s',(qualification,)).fetchone()[0]
        pending=next(c for c in proof['cells'] if c['state']=='pending')
        cell=assess_gap(self.connection,run_id,2,{'kind':'cell','qualification_id':qualification,'table':pending['table'],'cell':pending['cell']})
        self.assertEqual(cell['state'],'structural_pending')

    def test_ez_empty_subpixel_native_mask_still_withholds_local_ownership(self):
        raw=long_native_fixture()+b'\n% d4-a-subpixel '+uuid4().hex.encode()+b'\n'
        _,run_id,_,_=retained_run(self.connection,self.storage,raw,'vision-subpixel',[1])
        region=recover_region(self.connection,self.storage,run_id,1,'uncovered',(0,0,500,60))
        candidate=self.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(region['candidate_id'],)).fetchone()[0]
        self.assertEqual((candidate['words'],candidate['derivation']['masks']),([],[]))
        self.assertEqual(candidate['derivation']['uncertainties'][0]['code'],'native_mask_empty_or_outside_crop')
        value=assess_gap(self.connection,run_id,1,{'kind':'ocr_region','ocr_candidate_id':region['candidate_id'],
            'mixed_region_id':region['region_id'],'crop':[0,0,500,60]})
        self.assertEqual(value['state'],'structural_pending')
        self.assertEqual(value['deterministic_refs']['native_target_overlap_word_orders'],[0])

    def test_g_failed_ocr_is_engineering_pending_without_fabricated_words(self):
        def failed(*args):
            raise OSError('Explicit deterministic OCR I/O failure')
        with self.assertRaises(OSError):
            recover_region(self.connection,self.storage,self.run_id,1,'uncovered',(25,55,225,205),uncovered=failed)
        row=self.connection.execute('''SELECT region_id FROM public.dentro_iaia_mixed_region_decision
            WHERE run_id=%s AND status='failed' ORDER BY created_at DESC LIMIT 1''',(self.run_id,)).fetchone()[0]
        value=assess_gap(self.connection,self.run_id,1,{'kind':'mixed_failure','region_id':row})
        self.assertEqual((value['state'],value['word_orders']),('engineering_pending',[]))
        self.assertIsNone(request_pixel(self.connection,value['assessment_id'],provider=self.provider)['intent_id'])

    def test_h_profile_range_and_foreign_candidate_identities_are_exact(self):
        alternate=request_pixel(self.connection,self.assessed['assessment_id'],provider=MetadataProvider(keep_alive=61))
        self.assertNotEqual(alternate['physical_key'],self.intent['physical_key'])
        with self.assertRaises(ValueError):
            assess_gap(self.connection,self.run_id,1,literal(self.ocr,0,len(self.words)+1))
        with self.assertRaises(ValueError):
            assess_gap(self.connection,self.run_id,1,{**self.gap,'accepted':True})
        with self.assertRaises(ValueError):
            assess_gap(self.connection,self.run_id,1,literal('0'*64,0,1))

    def test_i_crash_before_and_after_intent_commit_keeps_discoverable_exact_input(self):
        assessment=assess_gap(self.connection,self.run_id,1,literal(self.ocr,2,3))
        identity=assessment['assessment_id']
        credentials="password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()"
        common='import os,time\nfrom pathlib import Path\nfrom rebuild.repair.test_vision_runtime import MetadataProvider,PauseIntent\nfrom rebuild.listings.runner import connect\nfrom rebuild.repair.vision_store import request_pixel\n'
        before=common+f"with PauseIntent.connect(os.environ['DATABASE_DSN'],autocommit=True,{credentials}) as c: request_pixel(c,{identity!r},provider=MetadataProvider())\n"
        self.kill_at_message(before,'UNCOMMITTED_INTENT')
        with connect() as fresh:
            listing=pending_pixels(fresh,self.run_id,self.intent['input']['profile_digest'],limit=64)
            self.assertIsNone(next(r['intent_id'] for r in listing['requests'] if r['assessment_id']==identity))
        after=common+f"with connect() as c: result=request_pixel(c,{identity!r},provider=MetadataProvider())\nprint(result['intent_id'],flush=True)\nwhile True: time.sleep(1)\n"
        committed=self.kill_at_message(after)
        with connect() as fresh:
            resumed=read_pixel(fresh,committed)
            self.assertEqual(resumed['assessment_id'],identity)
            self.assertFalse(resumed['dispatch_authorized'])

    def kill_at_message(self,code,expected=None):
        process=subprocess.Popen([sys.executable,'-B','-c',code],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            with selectors.DefaultSelector() as selected:
                selected.register(process.stdout,selectors.EVENT_READ)
                self.assertTrue(selected.select(15),'Metadata subprocess did not reach the requested boundary')
            message=process.stdout.readline().strip()
            if expected is not None:self.assertEqual(message,expected)
            process.kill()
            process.communicate(timeout=5)
            return message
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)

    def test_j_either_source_withdrawal_withholds_current_assessment_and_intent(self):
        source,run_id,_=native_run(self.connection,self.storage,self.raw)
        result=recover(self.connection,self.storage,run_id,1)
        value=assess_gap(self.connection,run_id,1,literal(result['candidate_id'],0,2))
        intent=request_pixel(self.connection,value['assessment_id'],provider=self.provider)
        revoke(self.connection,source,'files',1,'Explicit D4 source withdrawal')
        with self.assertRaises(StaleWork):read_pixel(self.connection,intent['intent_id'])
        counterpart_source,_=self.qualify_counterpart()
        native_now=assess_gap(self.connection,self.run_id,1,literal(self.ocr,154,155))
        self.assertEqual(read_assessment(self.connection,native_now['assessment_id'])['state'],'deterministic_supported')
        revoke(self.connection,counterpart_source,'exact-page',1,'Explicit D4 counterpart withdrawal')
        with self.assertRaises(StaleWork):read_assessment(self.connection,native_now['assessment_id'])

    def test_y_policy_withdrawal_withholds_old_inputs_but_keeps_physical_identity(self):
        revision=self.connection.execute('SELECT max(revision) FROM public.dentro_iaia_pixel_verification_policy').fetchone()[0]
        advance_policy(self.connection,revision,'Explicit D4-A current-assessment policy regression')
        with self.assertRaises(StaleWork):read_pixel(self.connection,self.intent['intent_id'])
        value=assess_gap(self.connection,self.run_id,1,self.gap)
        current=request_pixel(self.connection,value['assessment_id'],provider=self.provider)
        self.assertNotEqual(current['intent_id'],self.intent['intent_id'])
        self.assertEqual(current['physical_key'],self.intent['physical_key'])


if __name__=='__main__':
    unittest.main()
