"""Persisted selective cell qualification using actual EMATER Poppler/Docling evidence."""
import copy
import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

from rebuild.blind.test_handoff import NOTICE,POLICY,ROOT,WINDOW,receipt
from rebuild.evidence.cli import eligible
from rebuild.evidence.store import promote
from rebuild.evidence.test_runtime import AUTHORITY
from rebuild.extraction.cli import storage
from rebuild.extraction.queue import enroll,StaleWork
from rebuild.extraction.worker import work_one
from rebuild.listings.routes import register,revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.migrations.migrate import apply,load_migrations
from rebuild.native.cells import prove_cells
from rebuild.native.layout import layout_page
from rebuild.repair.store import qualify

REPO = Path(__file__).resolve().parents[2]


class RepairRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection,cls.storage = connect(),storage()
        apply(cls.connection,'iaia',load_migrations(REPO/'rebuild/migrations/iaia'))
        cls.models = Path(os.environ['LAYOUT_MODELS_ROOT'])
        cls.manifest = json.loads(Path(os.environ['LAYOUT_MODELS_MANIFEST']).read_bytes())
        cls.source = 'd31-emater-fixture-'+uuid4().hex
        raw = (REPO/'tests/fixtures/collectors/emater_2026_base.pdf').read_bytes()
        inputs = {'adapter':'handoff-v1','revision':1,'pages':[ROOT],
                  'handoff':{'notice':copy.deepcopy(NOTICE),'policy':copy.deepcopy(POLICY),'window':list(WINDOW)}}
        register(cls.connection,cls.source,'files',AUTHORITY,inputs)
        pages = {ROOT:'<a href="edicao">Concurso Público 007/2026</a>',
                 ROOT+'edicao':'<li>10/11/2026 <a href="a.pdf">EMATER official-byte fixture</a></li>',ROOT+'a.pdf':raw}
        def fetched(url,allowed,deadline,*,max_bytes):
            value = pages[url]
            return receipt(url,value,'application/pdf' if isinstance(value,bytes) else 'text/html')
        run(cls.connection,cls.source,'files',inputs,route_generation=1,fetcher=fetched)
        publication,item = eligible(cls.connection,cls.source,'files',10)[0]
        promote(cls.connection,cls.storage,cls.source,'files',publication,item)
        from rebuild.core.encoding import digest
        enrolled = enroll(cls.connection,cls.storage,cls.source,'files',publication,item,digest(raw))
        cls.run_id = enrolled['run_id']
        native_work = work_one(cls.connection,cls.storage,cls.run_id,page=2)
        assert native_work['status']=='checkpointed',native_work
        cls.native_id = native_work['candidate_id']
        cls.native = cls.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(cls.native_id,)).fetchone()[0]
        cls.before = copy.deepcopy(cls.native)
        cls.provisional = cls.connection.execute('''SELECT decision_id,proof FROM public.dentro_iaia_layout_qualification
            WHERE native_candidate_id=%s AND rule_version=1 ORDER BY decision_id''',(cls.native_id,)).fetchall()
        cls.layout_calls = 0
        def converted(raw,page,**settings):
            cls.layout_calls+=1
            return layout_page(raw,page,**settings)
        cls.result = qualify(cls.connection,cls.storage,cls.run_id,2,models_root=cls.models,models_manifest=cls.manifest,converter=converted)
        cls.layout = cls.connection.execute('SELECT candidate FROM public.dentro_iaia_layout_candidate WHERE candidate_id=%s',(cls.result['layout_candidate_id'],)).fetchone()[0]
        print(json.dumps({'actual_layout_calls':cls.layout_calls,'native_candidate_id':cls.native_id,
                          'layout_candidate_id':cls.result['layout_candidate_id'],'source_fixture':'official EMATER bytes; synthetic C transport'}),flush=True)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def matching(self,text):
        proof = self.result['proof']
        return next(cell for cell in proof['cells'] if self.layout['structures']['tables'][cell['table']]['data']['table_cells'][cell['cell']]['text']==text)

    def test_a_actual_role_salary_cells_have_exact_native_support_and_pair_geometry(self):
        role,salary = self.matching('Analista de Sistemas I'),self.matching('R$ 5.516,72')
        self.assertEqual((role['state'],salary['state']),('native_supported','native_supported'))
        self.assertTrue(any(set(link['cell_refs'])=={role['cell'],salary['cell']} and link['table']==role['table'] for link in self.result['proof']['associations']))
        self.assertFalse(self.result['proof']['fact_approval'])
        self.assertTrue(self.result['proof']['pending_cell_refs'])
        self.assertTrue(any(cell['state']=='native_supported' for cell in self.result['proof']['cells']))

    def test_b_cache_first_replay_invokes_no_layout_and_preserves_native_evidence(self):
        def forbidden(*args,**kwargs):
            raise AssertionError('Layout cache replay must not invoke ML')
        replay = qualify(self.connection,self.storage,self.run_id,2,models_root=self.models,models_manifest=self.manifest,converter=forbidden)
        self.assertEqual((replay['new_candidate'],replay['new_decision']),(0,0))
        self.assertEqual(replay['decision_id'],self.result['decision_id'])
        self.assertEqual(self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(self.native_id,)).fetchone()[0],self.before)

    def test_c_digit_mutation_is_pending_despite_original_value_elsewhere(self):
        changed = copy.deepcopy(self.layout)
        cell = self.matching('R$ 5.516,72')
        changed['structures']['tables'][cell['table']]['data']['table_cells'][cell['cell']]['text']='R$ 5.518,72'
        proof = prove_cells(self.native,changed)
        self.assertEqual(next(item['state'] for item in proof['cells'] if (item['table'],item['cell'])==(cell['table'],cell['cell'])),'pending')

    def test_d_wrong_geometry_with_same_model_row_cannot_link_salary(self):
        changed = copy.deepcopy(self.layout)
        cell = self.matching('R$ 5.516,72')
        box = changed['structures']['tables'][cell['table']]['data']['table_cells'][cell['cell']]['bbox']
        box.update(t=10.0,b=18.0)
        proof = prove_cells(self.native,changed)
        self.assertEqual(next(item['state'] for item in proof['cells'] if (item['table'],item['cell'])==(cell['table'],cell['cell'])),'pending')

    def test_e_foreign_document_or_page_context_is_rejected(self):
        for field,value in (('document_sha256','0'*64),('page',3)):
            changed = copy.deepcopy(self.layout)
            changed[field]=value
            with self.assertRaises(ValueError):
                prove_cells(self.native,changed)

    def test_f_current_rule_two_preserves_provisional_immutable_proofs(self):
        self.assertEqual(self.result['rule_version'],2)
        self.assertIn('pending_cell_ranges',self.result['proof'])
        self.assertEqual(self.connection.execute('''SELECT decision_id,proof FROM public.dentro_iaia_layout_qualification
            WHERE native_candidate_id=%s AND rule_version=1 ORDER BY decision_id''',(self.native_id,)).fetchall(),self.provisional)

    def test_g_comparison_budget_retains_supported_cells_and_explicit_pending_range(self):
        expanded = copy.deepcopy(self.layout)
        expanded['structures']['tables'][0]['data']['table_cells'].extend({} for _ in range(2100))
        proof = prove_cells(self.native,expanded)
        self.assertTrue(proof['pending_cell_ranges'])
        self.assertTrue(any(cell['state']=='native_supported' for cell in proof['cells']))
        self.assertTrue(proof['associations'])
        self.assertEqual(self.native,self.before)

    def test_z_revoked_current_source_cannot_select_cached_qualification(self):
        revoke(self.connection,self.source,'files',1,'Synthetic D3 cached selection revocation')
        with self.assertRaises(StaleWork):
            qualify(self.connection,self.storage,self.run_id,2,models_root=self.models,models_manifest=self.manifest)
        self.assertEqual(self.connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(self.native_id,)).fetchone()[0],self.before)


if __name__=='__main__':
    unittest.main()
