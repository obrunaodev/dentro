"""Actual PG/S3/native/layout header evidence; split geometry is an explicitly synthetic I/O fixture."""
import copy
import importlib.metadata
import json
import os
from pathlib import Path
import unittest
from uuid import uuid4
import psycopg

from rebuild.blind.test_handoff import NOTICE,POLICY,ROOT,WINDOW,receipt
from rebuild.evidence.cli import eligible
from rebuild.evidence.store import promote
from rebuild.evidence.test_runtime import AUTHORITY
from rebuild.extraction.cli import storage
from rebuild.extraction.queue import enroll,advance_policy,StaleWork
from rebuild.extraction.worker import work_one
from rebuild.core.encoding import canonical, digest
from rebuild.listings.routes import register,revoke
from rebuild.institutions.sync import connect
from rebuild.listings.runner import run
from rebuild.migrations.migrate import apply,load_migrations
from rebuild.native.layout import layout_page,CONFIGURATION
from rebuild.repair.header_store import qualify_headers,record_headers,read_header,review_boundary,revoke_boundary
from rebuild.repair.header_policy import default_scope,RULE_VERSION

REPO=Path(__file__).resolve().parents[2]


def retained_run(connection,store,raw,label,pages):
    source='d33-'+label+'-'+uuid4().hex
    inputs={'adapter':'handoff-v1','revision':1,'pages':[ROOT],
        'handoff':{'notice':copy.deepcopy(NOTICE),'policy':copy.deepcopy(POLICY),'window':list(WINDOW)}}
    register(connection,source,'files',AUTHORITY,inputs)
    retained={ROOT:'<a href="edicao">Concurso Público 007/2026</a>',
        ROOT+'edicao':'<li>10/11/2026 <a href="a.pdf">Explicit retained-byte header fixture</a></li>',ROOT+'a.pdf':raw}
    def fetched(url,allowed,deadline,*,max_bytes):
        value=retained[url]
        return receipt(url,value,'application/pdf' if isinstance(value,bytes) else 'text/html')
    run(connection,source,'files',inputs,route_generation=1,fetcher=fetched)
    publication,item=eligible(connection,source,'files',10)[0]
    promote(connection,store,source,'files',publication,item)
    enrolled=enroll(connection,store,source,'files',publication,item,digest(raw))
    for page in pages:
        assert work_one(connection,store,enrolled['run_id'],page=page)['status']=='checkpointed'
    return source,enrolled['run_id'],publication,item


def split_pdf():
    # Test-only two-page Helvetica PDF; all labels and positions are synthetic.
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>']
    for page,middle in ((1,'Local da'),(2,'Vaga')):
        top=170 if page==1 else 10
        body=' '.join(f'BT /F1 8 Tf {x} {210-top-8} Td ({text}) Tj ET' for x,text in ((10,'Cargo'),(65,middle),(120,'Jornada'))).encode()
        content=4 if page==1 else 6
        objects.extend([f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 180 210] /Resources << /Font << /F1 7 0 R >> >> /Contents {content} 0 R >>'.encode(),
                        b'<< /Length '+str(len(body)).encode()+b' >>\nstream\n'+body+b'\nendstream'])
    objects.append(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    raw=b'%PDF-1.4\n% explicit-synthetic-d33 '+uuid4().hex.encode()+b'\n'
    offsets=[0]
    for i,obj in enumerate(objects,1):
        offsets.append(len(raw))
        raw+=f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n'
    start=len(raw)
    raw+=b'xref\n0 8\n0000000000 65535 f \n'+b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets[1:])
    return raw+f'trailer\n<< /Size 8 /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n'.encode()


def synthetic_layout(connection,run_id,page,manifest):
    native=connection.execute('''SELECT c.candidate FROM public.dentro_iaia_native_page_work w
        JOIN public.dentro_iaia_native_decision d ON d.decision_id=w.decision_id
        JOIN public.dentro_iaia_native_candidate c ON c.candidate_id=d.candidate_id
        WHERE w.run_id=%s AND w.page=%s''',(run_id,page)).fetchone()[0]
    cells=[]
    for column in range(3):
        words=[word for word in native['words'] if 10+column*55<=word['bbox'][0]<65+column*55]
        box=[min(w['bbox'][0] for w in words),min(w['bbox'][1] for w in words),max(w['bbox'][2] for w in words),max(w['bbox'][3] for w in words)]
        cells.append({'text':' '.join(w['text'] for w in words),'bbox':dict(zip(('l','t','r','b'),box),coord_origin='TOPLEFT'),
            'row_span':1,'col_span':1,'start_row_offset_idx':0,'end_row_offset_idx':1,
            'start_col_offset_idx':column,'end_col_offset_idx':column+1,'column_header':True})
    box={'l':5,'r':175,'t':min(c['bbox']['t'] for c in cells)-2,'b':max(c['bbox']['b'] for c in cells)+2,'coord_origin':'TOPLEFT'}
    return {'format_version':1,'document_sha256':native['document_sha256'],'page':page,'page_map':{'1':page},
        'method':{'name':'docling-layout','version':importlib.metadata.version('docling')},
        'models_manifest_sha256':digest(canonical(sorted(manifest,key=lambda r:r['path']))),'configuration':dict(CONFIGURATION),
        'issues':[{'code':'explicit_synthetic_layout_io_fixture'}],
        'structures':{'page':{'page_no':page,'size':{'width':native['width'],'height':native['height']}},
            'tables':[{'prov':[{'page_no':page,'bbox':box}],'data':{'num_rows':1,'num_cols':3,'table_cells':cells}}]}}


class InterruptHeader(psycopg.Connection):
    def execute(self,query,*args,**kwargs):
        result=super().execute(query,*args,**kwargs)
        if str(query).lstrip().startswith('INSERT INTO public.dentro_iaia_header_correspondence'):
            raise ConnectionError('Explicit header SQL-boundary interruption')
        return result


class HeaderRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connection,cls.storage=connect(),storage()
        apply(cls.connection,'iaia',load_migrations(REPO/'rebuild/migrations/iaia'))
        cls.models=Path(os.environ['LAYOUT_MODELS_ROOT'])
        cls.manifest=json.loads(Path(os.environ['LAYOUT_MODELS_MANIFEST']).read_bytes())
        cls.raw=(REPO/'tests/fixtures/collectors/emater_2026_base.pdf').read_bytes()
        cls.source,cls.run_id,_,_=retained_run(cls.connection,cls.storage,cls.raw,'actual-emater',[2,3])
        calls=[]
        def converted(raw,page,**settings):
            calls.append(page)
            return layout_page(raw,page,**settings)
        cls.actual=qualify_headers(cls.connection,cls.storage,cls.run_id,2,models_root=cls.models,models_manifest=cls.manifest,converter=converted)
        cls.synthetic_raw=split_pdf()
        cls.synthetic_source,cls.synthetic_run,cls.publication,cls.item=retained_run(cls.connection,cls.storage,cls.synthetic_raw,'synthetic-split',[1,2])
        def fixture(raw,page,**settings):
            return synthetic_layout(cls.connection,cls.synthetic_run,page,settings['models_manifest'])
        cls.split=qualify_headers(cls.connection,cls.storage,cls.synthetic_run,1,models_root=cls.models,models_manifest=cls.manifest,
            mode='split_fragment',fragment_cells=[1,1],converter=fixture)
        print(json.dumps({'actual_emater_layout_calls':calls,'header_id':cls.actual['header_id'],
            'synthetic_split_header_id':cls.split['header_id'],'transport':'explicit retained-byte C fixture'}),flush=True)

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def test_a_actual_adjacent_pages_repeat_native_backed_leaves_with_fused_group_pending(self):
        proof=self.actual['proof']
        self.assertGreaterEqual(len(proof['repeated_headers']),5)
        self.assertTrue(any(p['reason']=='fused_physical_header_bands' for p in proof['pending']))
        self.assertFalse(proof['group_hierarchy_approval'])
        self.assertFalse(proof['row_inheritance'])
        self.assertFalse(self.actual['reviewed_header_continuity'])

    def test_b_replay_invokes_no_converter_and_no_new_proof(self):
        def forbidden(*args,**kwargs):
            raise AssertionError('Replay must not convert')
        result=qualify_headers(self.connection,self.storage,self.run_id,2,models_root=self.models,models_manifest=self.manifest,converter=forbidden)
        self.assertEqual((result['new_proof'],result['new_layout_candidates']),(0,0))
        self.assertEqual(result['header_id'],self.actual['header_id'])
        self.assertEqual(apply(self.connection,'iaia',load_migrations(REPO/'rebuild/migrations/iaia')),0)

    def test_c_synthetic_review_is_distinct_revocable_and_cannot_reactivate(self):
        result=self.split
        self.assertEqual(result['proof']['fragment_candidate']['state'],'physical_column_correspondence_only')
        self.assertFalse(result['reviewed_header_continuity'])
        review={'kind':'reviewed_split_header_boundary','reviewer':'explicit-synthetic-fixture-review',
                'reason':'Test-only reviewed page-boundary split, not an automatic real-world association','binding':result['review_binding']}
        reviewed=review_boundary(self.connection,self.synthetic_run,result['header_id'],review)
        self.assertTrue(reviewed['reviewed_header_continuity'])
        self.assertEqual(review_boundary(self.connection,self.synthetic_run,result['header_id'],review)['new_review'],0)
        revoke_boundary(self.connection,result['header_id'],'Synthetic review withdrawal')
        self.assertFalse(read_header(self.connection,self.synthetic_run,result['header_id'])['reviewed_header_continuity'])
        with self.assertRaises(StaleWork):
            review_boundary(self.connection,self.synthetic_run,result['header_id'],review)

    def test_d_review_rejects_accepted_flag_or_foreign_binding(self):
        with self.assertRaises(ValueError):
            review_boundary(self.connection,self.run_id,self.actual['header_id'],{'accepted':True})
        with self.assertRaises(ValueError):
            record_headers(self.connection,self.run_id,2,self.actual['proof']['right_qualification_id'],self.actual['proof']['left_qualification_id'])

    def test_e_sql_interruption_rolls_back_header_insert(self):
        from rebuild.repair.header_store import _load
        left,right=self.actual['proof']['left_qualification_id'],self.actual['proof']['right_qualification_id']
        scope=default_scope(_load(self.connection,left),_load(self.connection,right),mode='split_fragment',fragment_cells=[0,0])
        revision=self.connection.execute('SELECT native_policy_revision FROM public.dentro_iaia_layout_qualification WHERE decision_id=%s',(left,)).fetchone()[0]
        identity=digest(canonical([left,right,revision,RULE_VERSION,scope]))
        with InterruptHeader.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            with self.assertRaises(ConnectionError):
                record_headers(connection,self.run_id,2,left,right,scope=scope)
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_header_correspondence WHERE header_id=%s',(identity,)).fetchone()[0],0)

    def test_f_source_change_after_load_cannot_publish(self):
        owner=self
        source,run_id,_,_=retained_run(self.connection,self.storage,self.raw,'late-revoke',[2,3])
        class WithdrawAtLoad(psycopg.Connection):
            changed=False
            def execute(self,query,*args,**kwargs):
                result=super().execute(query,*args,**kwargs)
                if not self.changed and str(query).lstrip().startswith('SELECT n.candidate,l.candidate,q.proof'):
                    self.changed=True
                    revoke(owner.connection,source,'files',1,'Explicit source withdrawal between header fences')
                return result
        with WithdrawAtLoad.connect(os.environ['DATABASE_DSN'],autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as connection:
            with self.assertRaises(StaleWork):
                record_headers(connection,run_id,2,self.actual['proof']['left_qualification_id'],self.actual['proof']['right_qualification_id'])

    def test_y_policy_withdrawal_hides_old_proof_and_cache_requalifies_without_conversion(self):
        current=self.connection.execute('SELECT max(revision) FROM public.dentro_iaia_native_policy').fetchone()[0]
        advance_policy(self.connection,current,'Explicit D3.3 header-currentness regression')
        with self.assertRaises(StaleWork):
            read_header(self.connection,self.run_id,self.actual['header_id'])
        source,run_id,_,_=retained_run(self.connection,self.storage,self.raw,'policy-replay',[2,3])
        def forbidden(*args,**kwargs):
            raise AssertionError('Policy replay must reuse layout')
        result=qualify_headers(self.connection,self.storage,run_id,2,models_root=self.models,models_manifest=self.manifest,converter=forbidden)
        self.assertEqual(result['new_layout_candidates'],0)
        self.assertNotEqual(result['header_id'],self.actual['header_id'])
        type(self).fresh=(source,run_id,result['header_id'])

    def test_z_source_withdrawal_hides_current_header_evidence(self):
        source,run_id,header=self.fresh
        revoke(self.connection,source,'files',1,'Explicit D3.3 source-currentness regression')
        with self.assertRaises(StaleWork):
            read_header(self.connection,run_id,header)


if __name__=='__main__':
    unittest.main()
