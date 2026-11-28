"""Exercise reviewed reading order on retained native artifacts in isolated PostgreSQL."""
from itertools import groupby
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

from rebuild.extraction.cli import storage
from rebuild.extraction.queue import advance_policy, enroll, StaleWork
from rebuild.extraction.worker import work_one
from rebuild.core.encoding import digest
from rebuild.listings.routes import revoke
from rebuild.institutions.sync import connect
from rebuild.migrations.migrate import apply, load_migrations
from rebuild.publishers.publisher import extract_page as publisher_text
from rebuild.repair.test_native_copy import direct_native_run
from rebuild.repair.test_scan_runtime import native_run
from rebuild.catalog.act_evidence import read_native_window
from rebuild.catalog.act_scope import _current_review_locked, read_scope, register_scope, withdraw_scope
from rebuild.catalog.test_act_evidence_runtime import boxed_words, C44, FIXTURES, ROOT


ACTOR = 'e1-test-reviewer'
REASON = 'Synthetic scope review for isolated runtime verification'


class ActScopeRuntime(unittest.TestCase):
    def setUp(self):
        self.connection,self.client = connect(),storage()
        apply(self.connection,'iaia',load_migrations(ROOT/'rebuild/migrations/iaia'))

    def tearDown(self):
        self.connection.close()

    def locate(self, source, run_id):
        origin, = self.connection.execute('''SELECT origin_id FROM public.dentro_iaia_public_document_origin
            WHERE source_key=%s''',(source,)).fetchone()
        return read_native_window(self.connection,run_id,origin,limit=1)

    def synthetic(self, name='mg_two_pages.pdf', raw=None):
        if raw is None:
            raw = (FIXTURES/name).read_bytes()+b'\n% e1-scope '+uuid4().hex.encode()+b'\n'
        source,run_id,_ = native_run(self.connection,self.client,raw)
        return self.locate(source,run_id),raw

    def locators(self, snapshot, spans):
        page = snapshot['pages'][0]
        references = {key:page[key] for key in ('page','candidate_id','decision_id','decision_digest')}
        return {'version':1,'receipt_binding':snapshot['source']['receipt_binding'],'fragments':[
            {**references,'part':part,'start':start,'stop':stop} for part,start,stop in spans]}

    def register(self, snapshot, spans):
        source = snapshot['source']
        return register_scope(self.connection,source['run_id'],source['origin_id'],self.locators(snapshot,spans),ACTOR,REASON)

    def cli(self, *args):
        result = subprocess.run([sys.executable,'-m','rebuild.catalog.act_scope_cli',*args],
                                capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        return json.loads(result.stdout)

    def test_a_operator_cli_replays_same_review_and_official_alias_keeps_distinct_proof_id(self):
        raw = (FIXTURES/'dou_20260601_s3_p162.pdf').read_bytes()
        text = publisher_text(raw)
        source,run_id,_ = direct_native_run(self.connection,self.client,raw,text)
        snapshot = self.locate(source,run_id)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'locators.json'
            command = ('register','--run',run_id,'--origin',snapshot['source']['origin_id'],
                       '--locators',str(path),'--reviewer',ACTOR,'--reason',REASON)
            path.write_text(json.dumps(self.locators(snapshot,[(0,992,1001)])))
            first = self.cli(*command)
            path.write_text(json.dumps(self.locators(snapshot,[(0,992,996),(0,996,1001)])))
            replay = self.cli(*command)
        self.assertTrue(first['new_proof'])
        self.assertFalse(replay['new_proof'])
        self.assertEqual((first['scope_id'],first['proof_id']),(replay['scope_id'],replay['proof_id']))
        read = self.cli('read','--proof',first['proof_id'])
        self.assertEqual(read['status'],'verified')
        self.assertEqual(read['fragments'][0]['words'],snapshot['pages'][0]['words'][992:1001])
        self.assertNotIn('words',read['proof']['fragments'][0])
        alias_source,alias_run,_ = direct_native_run(self.connection,self.client,raw,text)
        alias = self.register(self.locate(alias_source,alias_run),[(0,992,1001)])
        self.assertEqual((alias['status'],alias['scope_id']),('verified',first['scope_id']))
        self.assertNotEqual(alias['proof_id'],first['proof_id'])

    def test_b_synthetic_split_review_preserves_two_official_acts_and_separate_annexes(self):
        snapshot,_ = self.synthetic(raw=(C44/'diary.bin').read_bytes())
        words = snapshot['pages'][0]['words']
        receita = [(0,(60,279,411,724)),(1,(60,724,411,879))]
        bcb = [(0,(60,879,411,1125)),(0,(425,68,780,264)),(1,(425,264,780,419))]
        reviewed = [self.register(snapshot,self.spans(words,rects)) for rects in (receita,bcb)]
        left,right = [read_scope(self.connection,value['proof_id']) for value in reviewed]
        self.assertEqual((left['status'],right['status']),('verified','verified'))
        self.assertNotEqual(left['scope_id'],right['scope_id'])
        for result,number,total in ((left,'5.505,','146'),(right,'5.508,','170')):
            self.assertIn(number,[word['text'] for word in result['fragments'][0]['words']])
            self.assertIn(total,[word['text'] for fragment in result['fragments'] if fragment['part']==1
                                 for word in fragment['words']])
            self.assertFalse(result['fact_approval'])
        body = [fragment['start'] for fragment in right['fragments'] if fragment['part']==0]
        self.assertLess(min(body),body[0])

    def spans(self, words, regions):
        result = []
        # Test-only visual boxes preserve official membership despite interleaved Poppler order.
        for part,box in regions:
            orders = [word['order'] for word in boxed_words(words,box)]
            for _,group in groupby(enumerate(orders),key=lambda item:item[1]-item[0]):
                run = [number for _,number in group]
                result.append((part,run[0],run[-1]+1))
        return result

    def test_c_both_overlapping_claims_hold_until_audited_withdrawal(self):
        snapshot,_ = self.synthetic()
        first = self.register(snapshot,[(0,0,4)])
        later = self.register(snapshot,[(0,2,6)])
        self.assertEqual(first['status'],'verified')
        self.assertEqual(later['status'],'contested')
        with self.assertRaisesRegex(ValueError,'read committed transaction'):
            _current_review_locked(self.connection,first['proof_id'],first['proof'])
        with self.connection.transaction():
            fenced = _current_review_locked(self.connection,first['proof_id'],first['proof'])
            self.assertEqual(fenced['status'],'contested')
        for item in (first,later):
            current = read_scope(self.connection,item['proof_id'])
            self.assertEqual(current['status'],'contested')
            self.assertNotIn('fragments',current)
        proof_id = later['proof_id']
        self.assertTrue(self.cli('withdraw','--proof',proof_id,'--reviewer',ACTOR,'--reason',REASON)['withdrawn'])
        self.assertFalse(withdraw_scope(self.connection,proof_id,'other-actor',REASON)['withdrawn'])
        row = self.connection.execute('SELECT revoked_by,revocation_reason FROM public.dentro_iaia_act_scope WHERE proof_id=%s',
                                      (proof_id,)).fetchone()
        self.assertEqual(row,(ACTOR,REASON))
        with self.assertRaises(StaleWork):
            read_scope(self.connection,proof_id)
        with self.assertRaises(StaleWork):
            self.register(snapshot,[(0,2,6)])
        self.assertEqual(read_scope(self.connection,first['proof_id'])['status'],'verified')

    def test_d_competitor_from_revoked_source_no_longer_holds_valid_alias(self):
        first,raw = self.synthetic()
        alias,_ = self.synthetic(raw=raw)
        current = self.register(first,[(0,0,4)])
        competing = self.register(alias,[(0,2,6)])
        self.assertEqual(read_scope(self.connection,current['proof_id'])['status'],'contested')
        revoke(self.connection,alias['source']['source_key'],'files',1,'Synthetic source withdrawal')
        with self.assertRaises(StaleWork):
            read_scope(self.connection,competing['proof_id'])
        self.assertEqual(read_scope(self.connection,current['proof_id'])['status'],'verified')

    def test_e_foreign_receipt_and_unaccepted_native_page_cannot_register(self):
        snapshot,_ = self.synthetic()
        values = self.locators(snapshot,[(0,0,1)])
        source = snapshot['source']
        with self.assertRaises(StaleWork):
            register_scope(self.connection,source['run_id'],source['origin_id'],{**values,'receipt_binding':'0'*64},ACTOR,REASON)
        pending,_ = self.synthetic('scanned_official_act.pdf')
        source = pending['source']
        with self.assertRaises(StaleWork):
            register_scope(self.connection,source['run_id'],source['origin_id'],
                           {**values,'receipt_binding':source['receipt_binding']},ACTOR,REASON)

    def test_f_thirty_three_disjoint_aliases_do_not_use_the_competing_scope_budget(self):
        snapshot,raw = self.synthetic()
        aliases = [self.register(snapshot,[(0,3,5)])]
        for _ in range(32):
            alias,_ = self.synthetic(raw=raw)
            aliases.append(self.register(alias,[(0,3,5)]))
        self.assertEqual(len({item['proof_id'] for item in aliases}),33)
        self.assertEqual(len({item['scope_id'] for item in aliases}),1)
        selected = self.register(snapshot,[(0,0,2)])
        self.assertEqual(selected['status'],'verified')
        self.assertEqual(read_scope(self.connection,selected['proof_id'])['status'],'verified')

        target_origin,_ = self.synthetic(raw=raw)
        overlapping = self.register(target_origin,[(0,4,6)])
        self.assertEqual(overlapping['status'],'contested')
        earlier = sorted(aliases,key=lambda item:item['proof_id'])[:-1]
        origins = [item['proof']['source']['origin_id'] for item in earlier]
        with self.connection.transaction(force_rollback=True):
            # Simulate stale exact-C evidence only inside this fixture transaction.
            changed = self.connection.execute('''UPDATE public.dentro_iaia_listing_page p SET discovery_evidence=
                jsonb_set(p.discovery_evidence,'{receipt,retrieved_at}',to_jsonb(%s::text))
                FROM public.dentro_iaia_public_document_origin o WHERE o.origin_id=ANY(%s::char(64)[])
                  AND (p.scan_id,p.page_number)=(o.receipt_scan_id,o.receipt_page)''',
                ('2001-01-01T00:00:00+00:00',origins)).rowcount
            self.assertEqual(changed,32)
            fenced = _current_review_locked(self.connection,overlapping['proof_id'],overlapping['proof'])
            self.assertEqual((fenced['status'],fenced['reason']),('pending','competing_proof_budget'))
        self.assertEqual(read_scope(self.connection,overlapping['proof_id'])['status'],'contested')

    def test_g_withdrawn_duplicate_does_not_hide_its_live_overlapping_alias(self):
        snapshot,raw = self.synthetic()
        target = self.register(snapshot,[(0,0,2)])
        first = self.register(snapshot,[(0,1,3)])
        alias,_ = self.synthetic(raw=raw)
        second = self.register(alias,[(0,1,3)])
        self.assertEqual(first['scope_id'],second['scope_id'])
        self.assertNotEqual(first['proof_id'],second['proof_id'])
        withdrawn,live = sorted((first['proof_id'],second['proof_id']))
        self.assertTrue(withdraw_scope(self.connection,withdrawn,ACTOR,REASON)['withdrawn'])
        contested = read_scope(self.connection,target['proof_id'])
        self.assertEqual((contested['status'],contested['competing_proof_id']),('contested',live))
        self.assertTrue(withdraw_scope(self.connection,live,ACTOR,REASON)['withdrawn'])
        self.assertEqual(read_scope(self.connection,target['proof_id'])['status'],'verified')

    def test_h_genuine_distinct_overlaps_still_trigger_the_scope_budget(self):
        snapshot,_ = self.synthetic('dou_20260601_s3_p162.pdf')
        target = self.register(snapshot,[(0,2,3)])
        competitors = [self.register(snapshot,[(0,2,stop)]) for stop in range(4,37)]
        self.assertEqual(len({item['scope_id'] for item in competitors}),33)
        pending = read_scope(self.connection,target['proof_id'])
        self.assertEqual((pending['status'],pending['reason']),('pending','competing_scope_budget'))
        self.assertNotIn('fragments',pending)

    def test_z_policy_requalification_keeps_logical_scope_and_rotates_proof(self):
        snapshot,raw = self.synthetic()
        first = self.register(snapshot,[(0,0,4)])
        advance_policy(self.connection,snapshot['native_policy_revision'],'Synthetic scope policy change')
        with self.assertRaises(StaleWork):
            read_scope(self.connection,first['proof_id'])
        source,provenance = snapshot['source'],snapshot['provenance']
        enrolled = enroll(self.connection,self.client,source['source_key'],provenance['listing_key'],
                          provenance['publication_id'],provenance['material_digest'],digest(raw))
        self.assertTrue(work_one(self.connection,self.client,enrolled['run_id'],page=1)['cache_hit'])
        current = self.register(self.locate(source['source_key'],enrolled['run_id']),[(0,0,4)])
        self.assertEqual((current['scope_id'],current['status']),(first['scope_id'],'verified'))
        self.assertNotEqual(current['proof_id'],first['proof_id'])
