"""Actual official native bytes and scoped counterpart mechanics; C transport is an explicit fixture."""
import copy
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

import psycopg

from rebuild.extraction.cli import storage
from rebuild.extraction.queue import StaleWork,enroll
from rebuild.extraction.worker import work_one
from rebuild.evidence.cli import eligible
from rebuild.evidence.store import promote
from rebuild.core.encoding import digest
from rebuild.listings.routes import register,revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.publishers.publisher import qualify as qualify_publisher,extract_page
from rebuild.native.ocr import ocr_page
from rebuild.migrations.migrate import apply,load_migrations
from rebuild.repair.scan import recover
from rebuild.repair.test_scan_runtime import native_run,REPO
from rebuild.repair.native_copy_scope import derive,_members
from rebuild.repair.native_copy_store import qualify,apply_copy,preferred,revoke_qualification,_scoped_identity,_windows
from rebuild.repair.verification_read import evidence,decisions
from rebuild.repair.verification_store import advance_policy,verify_page
from rebuild.repair.test_verification_runtime import FixtureProvider


def reviewed(scan,native):
    def scope(candidate,orders):
        words=[candidate['words'][index] for index in orders]
        box=[min(w['bbox'][0] for w in words),min(w['bbox'][1] for w in words),
             max(w['bbox'][2] for w in words),max(w['bbox'][3] for w in words)]
        return {'boxes':[box],'word_orders':orders}
    return {'version':1,'reviewer':'independent-fixture-act-scope-review','reason':'Visual act correspondence, explicit native/scan word scopes',
        'publication':{'date':'2026-06-01','edition':'101','section':'3','printed_page':'162','act_date':'2026-05-29'},
        'publication_evidence':{'scan':{'date':[6],'edition':[9],'section':[12],'printed_page':[15],'act_date':list(range(28,33))},
                                'copy':{'date':list(range(7,12)),'edition':[5],'section':[1],'printed_page':[1547],'act_date':list(range(996,1001))}},
        'scan_scope':scope(scan,list(range(24,208))),
        'copy_scope':scope(native,list(range(986,1170))+list(range(1279,1285))),
        'anchors':[{'role':'start','scan_words':list(range(24,33)),'copy_words':list(range(992,1001))},
                   {'role':'body','scan_words':list(range(117,122)),'copy_words':list(range(1085,1090))},
                   {'role':'identity','scan_words':[201],'copy_words':[1169]},
                   {'role':'stop','scan_words':list(range(204,208)),'copy_words':list(range(1281,1285))}]}


def neighbor_scope(candidate):
    orders=list(range(1285,1293))+list(range(1305,1311))+list(range(1455,1547))
    words=[candidate['words'][index] for index in orders]
    box=[min(w['bbox'][0] for w in words),min(w['bbox'][1] for w in words),
         max(w['bbox'][2] for w in words),max(w['bbox'][3] for w in words)]
    return {'boxes':[box],'word_orders':orders}


def direct_native_run(connection,client,raw,text):
    policy=json.loads((REPO/'tests/fixtures/collectors/dou_20260601_s3_p162.c2-policy.json').read_text())
    policy['relationship']['publisher_key']='native-copy-test-'+uuid4().hex
    qualified=qualify_publisher(connection,policy,raw,text)
    inputs={'adapter':'qualified-direct-pdf-v1','revision':1,'pages':[policy['reader']['source_url']],
            'direct':{'qualification_id':qualified['qualification_id'],'policy':policy}}
    source='native-copy-direct-'+uuid4().hex
    authority={'authority_url':policy['relationship']['publisher_url'],'scope':'Reviewed exact official page test route',
               'link_text':'Reviewed exact official page test route','effective_from':policy['reader']['publication_date'],
               'effective_until':policy['reader']['publication_date'],'adapter':inputs['adapter']}
    register(connection,source,'exact-page',authority,inputs)
    def fetched(url,allowed,deadline,*,max_bytes):
        if url!=policy['reader']['source_url'] or allowed!=[url]:
            raise AssertionError('Direct fixture attempted a different publisher page')
        return {'requested_url':url,'url':url,'hops':[{'url':url,'status':200}],'content_type':'application/pdf',
                'sha256':digest(raw),'raw':raw,'retrieved_at':datetime.now(timezone.utc).isoformat()}
    run(connection,source,'exact-page',inputs,route_generation=1,fetcher=fetched)
    version=eligible(connection,source,'exact-page',10)[0]
    promote(connection,client,source,'exact-page',*version)
    enrolled=enroll(connection,client,source,'exact-page',*version,digest(raw))
    completed=work_one(connection,client,enrolled['run_id'],page=1)
    if completed['status']!='checkpointed':
        raise AssertionError(completed)
    return source,enrolled['run_id'],completed['candidate_id']


class InterruptNativeProof(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        result=super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_native_copy_span_decision'):
            raise ConnectionError('Synthetic scoped-copy proof interruption')
        return result


class NativeCounterpartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection,cls.client=connect(),storage()
        cls.label=uuid4().hex
        migrations=load_migrations(REPO/'rebuild/migrations/iaia')
        apply(cls.connection,'iaia',migrations)
        cls.assert_migration_repeat=apply(cls.connection,'iaia',migrations)
        cls.scan_raw=(REPO/'tests/fixtures/collectors/scanned_official_act.pdf').read_bytes()+b'\n% native-copy-test '+cls.label.encode()+b'\n'
        cls.copy_raw=(REPO/'tests/fixtures/collectors/dou_20260601_s3_p162.pdf').read_bytes()
        cls.copy_text=extract_page(cls.copy_raw)
        if digest(cls.copy_raw)!='70df66c86f9e6172f0472c5f09e40a318f06d26e26d548e1d688b9c0f56efb2e':
            raise AssertionError('Official counterpart fixture digest changed')
        cls.scan_source,cls.scan_run,_=native_run(cls.connection,cls.client,cls.scan_raw)
        result=recover(cls.connection,cls.client,cls.scan_run,1)
        cls.ocr_id=result['candidate_id']
        cls.copy_source,cls.copy_run,cls.native_id=direct_native_run(cls.connection,cls.client,cls.copy_raw,cls.copy_text)
        cls.scan=cls.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(cls.ocr_id,)).fetchone()[0]
        cls.native=cls.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(cls.native_id,)).fetchone()[0]
        cls.review=reviewed(cls.scan,cls.native)
        cls.qualification=qualify(cls.connection,cls.scan_run,1,cls.ocr_id,cls.copy_run,1,cls.review)['qualification_id']
        cls.work=apply_copy(cls.connection,cls.qualification,max_regions=16)
        cls.follow=apply_copy(cls.connection,cls.qualification,after_word=cls.work['next_word'],max_regions=16)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def read(self,region):
        return evidence(self.connection,self.scan_run,1,self.ocr_id,region['decision_id'])

    def test_a_actual_act_membership_retains_native_positions_and_zero_replay(self):
        proof=derive(self.scan,self.native,self.review)
        self.assertEqual(len(proof['copy_words']),190)
        self.assertFalse(set(range(1170,1279))&set(proof['copy_words']))
        self.assertNotIn(1285,proof['copy_words'])
        self.assertEqual(len(proof['pairs']),184)
        self.assertEqual(self.assert_migration_repeat,0)
        repeated=qualify(self.connection,self.scan_run,1,self.ocr_id,self.copy_run,1,self.review)
        self.assertEqual(repeated['new_qualification'],0)
        self.assertTrue(all(row['new_decision']==0 for row in apply_copy(self.connection,self.qualification,max_regions=16)['regions']))
        selected=preferred(self.connection,self.qualification,limit=64)
        self.assertEqual(selected['document_sha256'],digest(self.copy_raw))
        self.assertEqual(selected['page'],1)
        self.assertTrue(selected['origins'])
        self.assertEqual(selected['words'][0]['order'],986)

    def test_b_wrong_ordinals_dispute_while_preferred_native_is_correct(self):
        all_regions=self.work['regions']+self.follow['regions']
        for order in (154,162,175):
            region=next(r for r in all_regions if r['start_word']<=order<r['end_word'])
            selected=self.read(region)
            self.assertTrue(any(span['word']==order for span in selected['current']['disputed']))
            self.assertTrue(any(word['text'].endswith('ª') for word in selected['candidate']['words']))
        self.assertEqual([self.scan['words'][i]['text'] for i in (154,162,175)],['18º','69º','294º'])
        first=self.read(all_regions[0])
        self.assertTrue(first['current']['span_fully_supported'])
        self.assertEqual(first['candidate']['proof_kind'],'official_native_counterpart')

    def test_c_repeated_anchor_neighbor_act_and_overlap_membership_cannot_qualify(self):
        ambiguous=copy.deepcopy(self.review)
        ambiguous['anchors'][1]={'role':'body','scan_words':[118],'copy_words':[1086]}
        with self.assertRaises(ValueError):
            derive(self.scan,self.native,ambiguous)
        leaked=copy.deepcopy(self.review)
        leaked['copy_scope']['word_orders'].append(1285)
        with self.assertRaises(ValueError):
            derive(self.scan,self.native,leaked)
        extended=copy.deepcopy(leaked)
        extended['copy_scope']['boxes'][0][3]=self.native['words'][1285]['bbox'][3]
        self.assertEqual(len(_members(self.native,extended['copy_scope'])),191)
        with self.assertRaisesRegex(ValueError,'Stop anchors must end'):
            derive(self.scan,self.native,extended)
        neighbor=copy.deepcopy(self.review)
        neighbor['copy_scope']=neighbor_scope(self.native)
        self.assertEqual(len(_members(self.native,neighbor['copy_scope'])),106)
        with self.assertRaisesRegex(ValueError,'Act-date evidence must belong'):
            derive(self.scan,self.native,neighbor)
        for field,value in [('date','2026-06-02'),('edition','102'),('section','2'),('printed_page','161'),('act_date','2026-05-28')]:
            wrong=copy.deepcopy(self.review)
            wrong['publication'][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):
                derive(self.scan,self.native,wrong)

    def test_d_source_withdrawal_on_either_side_withholds_its_qualification(self):
        for side in ('scan','copy'):
            raw=self.scan_raw if side=='scan' else self.copy_raw
            source,run_id,_=(native_run(self.connection,self.client,raw) if side=='scan'
                             else direct_native_run(self.connection,self.client,raw,self.copy_text))
            if side=='scan':
                recover(self.connection,self.client,run_id,1)
            scan_run=run_id if side=='scan' else self.scan_run
            copy_run=run_id if side=='copy' else self.copy_run
            q=qualify(self.connection,scan_run,1,self.ocr_id,copy_run,1,self.review)['qualification_id']
            apply_copy(self.connection,q,max_regions=1)
            revoke(self.connection,source,'files' if side=='scan' else 'exact-page',1,'Synthetic either-side counterpart withdrawal')
            with self.subTest(side=side),self.assertRaises(StaleWork):
                preferred(self.connection,q)
            with self.assertRaises(StaleWork):
                apply_copy(self.connection,q)

    def test_e_sql_interruption_retains_no_partial_proof_then_replays(self):
        _,copy_run,_=direct_native_run(self.connection,self.client,self.copy_raw,self.copy_text)
        q=qualify(self.connection,self.scan_run,1,self.ocr_id,copy_run,1,self.review)['qualification_id']
        with InterruptNativeProof.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            with self.assertRaises(ConnectionError):
                apply_copy(connection,q,max_regions=1)
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_native_copy_span_decision WHERE qualification_id=%s',(q,)).fetchone()[0],0)
        self.assertEqual(apply_copy(self.connection,q,max_regions=1)['regions'][0]['new_decision'],1)

    def test_f_combined_pixel_and_native_proof_budget_is_one_cap(self):
        for index in range(64):
            provider=FixtureProvider(self.scan,'copy-combined-'+self.label+'-'+str(index),after_word=24)
            verify_page(self.connection,self.client,self.scan_run,1,self.ocr_id,provider=provider,after_word=24,max_regions=1)
        current=self.read(self.work['regions'][0])['current']
        self.assertEqual(current['state'],'unknown_budget')
        self.assertEqual(current['supported'],[])
        self.assertTrue(any(row['proof_kind']=='official_native_counterpart' for row in decisions(self.connection,self.scan_run,1,self.ocr_id,limit=64)['decisions']))

    def test_g_source_revoked_during_native_read_cannot_publish_qualification_or_proof(self):
        for operation in ('qualification','proof'):
            source,copy_run,_=direct_native_run(self.connection,self.client,self.copy_raw,self.copy_text)
            q=qualify(self.connection,self.scan_run,1,self.ocr_id,copy_run,1,self.review)['qualification_id'] if operation=='proof' else None
            fired=[]
            class RevokeAfterNativeRead(psycopg.Connection):
                def execute(self,query,*args,**kwargs):
                    result=super().execute(query,*args,**kwargs)
                    if str(query).lstrip().startswith('SELECT candidate FROM public.dentro_iaia_native_candidate') and not fired:
                        fired.append(True)
                        with connect() as other:
                            revoke(other,source,'exact-page',1,'Synthetic source change while native evidence was read')
                    return result
            with RevokeAfterNativeRead.connect(os.environ['DATABASE_DSN'],autocommit=True,
                    password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
                with self.subTest(operation=operation),self.assertRaises(StaleWork):
                    if operation=='proof':
                        apply_copy(connection,q,max_regions=1)
                    else:
                        qualify(connection,self.scan_run,1,self.ocr_id,copy_run,1,self.review)
            self.assertEqual(fired,[True])
            table='dentro_iaia_native_copy_span_decision' if q else 'dentro_iaia_native_copy_qualification'
            column='qualification_id' if q else 'copy_run_id'
            self.assertEqual(self.connection.execute('SELECT count(*) FROM public.'+table+' WHERE '+column+'=%s',(q if q else copy_run,)).fetchone()[0],0)

    def test_h_current_c2_act_identifier_cannot_be_borrowed_from_a_neighbor(self):
        reader={'act_identifier':' '.join(w['text'] for w in self.native['words'][992:995]),
                'issuing_authority':' '.join(w['text'] for w in self.native['words'][986:992])}
        self.assertEqual(_scoped_identity(reader,self.native,self.review)['act_identifier_words'],[992,993,994])
        foreign=copy.deepcopy(reader)
        foreign['act_identifier']=' '.join(w['text'] for w in self.native['words'][1289:1295])
        with self.assertRaises(ValueError):
            _scoped_identity(foreign,self.native,self.review)
        prefix=copy.deepcopy(self.review)
        prefix['copy_scope']['boxes'][0][1]=self.native['words'][905]['bbox'][1]
        prefix['copy_scope']['word_orders']=[905,906,907,908]+prefix['copy_scope']['word_orders']
        self.assertEqual(len(_members(self.native,prefix['copy_scope'])),194)
        derive(self.scan,self.native,prefix)
        with self.assertRaisesRegex(ValueError,'prefix'):
            _scoped_identity(reader,self.native,prefix)
        borrowed=copy.deepcopy(self.review)
        borrowed['copy_scope']=neighbor_scope(self.native)
        self.assertEqual(len(_members(self.native,borrowed['copy_scope'])),106)
        with self.assertRaises(ValueError):
            _scoped_identity(reader,self.native,borrowed)
        with self.assertRaisesRegex(ValueError,'Act-date evidence must belong'):
            derive(self.scan,self.native,borrowed)

    def test_i_handoff_copy_cannot_mint_official_native_counterpart(self):
        _,copy_run,_=native_run(self.connection,self.client,self.copy_raw)
        with self.assertRaisesRegex(ValueError,'requires current qualified direct C2'):
            qualify(self.connection,self.scan_run,1,self.ocr_id,copy_run,1,self.review)

    def test_j_long_valid_ocr_word_is_held_without_blocking_good_checkpoints(self):
        source={'words':[{'text':'good'},{'text':'x'*10000},{'text':'after'}]}
        windows,cursor=_windows({'scan_words':[0,1,2]},source,0,3)
        self.assertEqual([window['state'] for window in windows],['planned','held_character_bound','planned'])
        self.assertIsNone(cursor)
        raw=self.scan_raw+b'\n% long-observation '+uuid4().hex.encode()+b'\n'
        _,scan_run,_=native_run(self.connection,self.client,raw)
        def long_word(raw,page,crop):
            candidate=ocr_page(raw,page,crop)
            candidate['words'][100]['text']='x'*10000
            return candidate
        observed=recover(self.connection,self.client,scan_run,1,ocr=long_word)
        scan=self.connection.execute('SELECT candidate FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(observed['candidate_id'],)).fetchone()[0]
        q=qualify(self.connection,scan_run,1,observed['candidate_id'],self.copy_run,1,reviewed(scan,self.native))['qualification_id']
        result=apply_copy(self.connection,q,after_word=96,max_regions=4)
        self.assertTrue(any(row.get('status')=='held_character_bound' and row['start_word']==100 for row in result['regions']))
        self.assertEqual(sum(row['new_decision'] for row in result['regions']),3)
        self.assertEqual(len(scan['words'][100]['text']),10000)

    def test_y_revoked_pair_cannot_regenerate_under_new_global_verifier_policy(self):
        _,copy_run,_=direct_native_run(self.connection,self.client,self.copy_raw,self.copy_text)
        q=qualify(self.connection,self.scan_run,1,self.ocr_id,copy_run,1,self.review)['qualification_id']
        apply_copy(self.connection,q,max_regions=1)
        self.assertTrue(revoke_qualification(self.connection,q,'Mistaken fixture scope pairing')['revoked'])
        revision=self.connection.execute('SELECT max(revision) FROM public.dentro_iaia_pixel_verification_policy').fetchone()[0]
        advance_policy(self.connection,revision,'Synthetic policy revalidation cannot revive reviewed grants')
        with self.assertRaises(StaleWork):
            apply_copy(self.connection,q)
        with self.assertRaises(StaleWork):
            qualify(self.connection,self.scan_run,1,self.ocr_id,copy_run,1,self.review)


if __name__=='__main__':
    unittest.main()
