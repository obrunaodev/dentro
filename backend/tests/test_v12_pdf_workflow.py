"""Exercise CPU escalation with real PDFs, OCR, PostgreSQL and restricted decisions."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from pypdf import PdfReader,PdfWriter
from pypdf.generic import DecodedStreamObject,DictionaryObject,NameObject,NumberObject
from psycopg.conninfo import conninfo_to_dict,make_conninfo

from app.pdf_text import ExtractionError,native_pdf_page
from test_ingestion_gazette import edition_pdf
import test_v12_retained_pdf_selection as selection_tests
from tools.validate_page_validation_upgrade import provision_runtime_logins,validation_rehearsal


def image_backed_pdf():
    """Keep real native text above a full-page image to reproduce conservative rejection."""
    writer=PdfWriter()
    writer.clone_document_from_reader(PdfReader(io.BytesIO(edition_pdf([
        ['Documento oficial com requisitos para o cargo de Analista.',
         'Remuneracao mensal de 5000 reais e jornada semanal de 40 horas.']]))))
    page=writer.pages[0];image=DecodedStreamObject();image.set_data(b'\xff\xff\xff')
    image.update({NameObject('/Type'):NameObject('/XObject'),NameObject('/Subtype'):NameObject('/Image'),
        NameObject('/Width'):NumberObject(1),NameObject('/Height'):NumberObject(1),
        NameObject('/ColorSpace'):NameObject('/DeviceRGB'),NameObject('/BitsPerComponent'):NumberObject(8)})
    page['/Resources'][NameObject('/XObject')]=DictionaryObject({NameObject('/Background'):writer._add_object(image)})
    stream=DecodedStreamObject();stream.set_data(b'q 612 0 0 792 0 0 cm /Background Do Q\n'+page.get_contents().get_data())
    page[NameObject('/Contents')]=writer._add_object(stream)
    output=io.BytesIO();writer.write(output);return output.getvalue()


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class PdfWorkflowPostgresTest(unittest.TestCase):
    setUp=selection_tests.RetainedPdfPostgresTest.setUp
    document=selection_tests.RetainedPdfPostgresTest.document
    cache=selection_tests.RetainedPdfPostgresTest.cache
    legacy=selection_tests.RetainedPdfPostgresTest.legacy
    archive=selection_tests.RetainedPdfPostgresTest.archive

    def prepare(self,body):
        from app.postgres import PostgresRepository
        self.doc=self.document(body);self.legacy(self.doc)
        self.cached=self.cache(self.doc,payload={'page':1,'text':'Forged accepted legacy text.','validation':{'accepted':True}})
        self.pdf=self.archive(self.doc,body)
        names={'host':'PGHOST','port':'PGPORT','dbname':'PGDATABASE','user':'PGUSER','password':'PGPASSWORD','options':'PGOPTIONS'}
        env=patch.dict(os.environ,{**{names[k]:v for k,v in conninfo_to_dict(self.repo.database_url).items() if k in names},
            'DOCLING_ARTIFACTS_PATH':str(self.root/'missing-models')})
        env.start();self.addCleanup(env.stop)
        urls=provision_runtime_logins()
        self.urls={k:make_conninfo(self.repo.database_url,**conninfo_to_dict(v)) for k,v in urls.items()}
        self.application=object.__new__(PostgresRepository);self.application.database_url=self.urls['application']

    def execute(self):
        return validation_rehearsal(self.application,self.urls['validator'],self.root)

    def receipt(self):
        return json.loads((self.root/'pdf-workflow.json').read_text())

    def counts(self):
        with self.repo.connection() as db:
            return tuple(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0] for table in
                ('discovery_records','page_validation_requests','page_validation_decisions','page_validation_outbox'))

    def assert_preserved(self):
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT payload FROM document_page_versions').fetchone()[0],json.dumps(self.cached))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state='running'").fetchone()[0],0)

    @contextmanager
    def layout_boundary(self,text=None,unavailable=False,candidate=None,ocr_text=None):
        # Only the external layout producer is substituted; OCR and trusted validation stay real.
        original=subprocess.Popen;seen=[]
        def launch(command,*args,**kwargs):
            if isinstance(command,list) and len(command)>4 and command[2]=='tools.v12_pdf_cpu':
                seen.append(command[4])
                if command[4]=='layout':
                    content=({'page':1,'text':text,'layout':{'engine':'controlled-external-fixture'}} if candidate is None else candidate)
                    content={**content,'validation':{'accepted':False,'reason':'worker_decision_required'}}
                    script=('raise SystemExit(1)' if unavailable else
                        'print('+repr(json.dumps({'total_pages':1,'first_page':1}))+');print('+repr(json.dumps(content))+')')
                    command=[sys.executable,'-c',script]
                elif ocr_text is not None:
                    content={'page':1,'text':ocr_text,'ocr_confidence':99,
                        'validation':{'accepted':False,'reason':'worker_decision_required'}}
                    command=[sys.executable,'-c','print('+repr(json.dumps({'total_pages':1,'first_page':1}))+');print('+repr(json.dumps(content))+')']
            return original(command,*args,**kwargs)
        with patch('subprocess.Popen',side_effect=launch):yield seen

    def test_native_fast_path_does_not_start_layout_or_ocr(self):
        self.prepare(edition_pdf([['Documento oficial com informacoes suficientes para leitura nativa e verificacao.']]))
        with self.layout_boundary(unavailable=True) as seen:result=self.execute()
        self.assertEqual(result['accepted_stage'],'native');self.assertEqual(seen,[])
        self.assertEqual(len(result['worker_outcomes']),4);self.assert_preserved()

    def test_image_heavy_native_rejection_escalates_to_real_ocr(self):
        self.prepare(image_backed_pdf())
        with self.layout_boundary(unavailable=True) as seen:result=self.execute()
        self.assertEqual(result['accepted_stage'],'ocr');self.assertEqual(seen,['layout','ocr'])
        native=result['worker_outcomes'][1]
        self.assertEqual((native['outcome'],native['reason']),('rejected','substantial_image_content'))
        self.assertEqual([r['outcome'] for r in result['worker_outcomes'][-3:]],['accepted','unresolved','accepted'])
        self.assertEqual(len(self.receipt()['extraction_failures']),1);self.assert_preserved()

    def test_layout_success_stops_escalation_after_real_independent_validation(self):
        self.prepare(image_backed_pdf());text=native_pdf_page(str(self.pdf),1)['text']
        with self.layout_boundary(text) as seen:result=self.execute()
        self.assertEqual(result['accepted_stage'],'layout');self.assertEqual(seen,['layout'])
        self.assertEqual(result['worker_outcomes'][1]['outcome'],'rejected');self.assert_preserved()

    def test_wrong_layout_number_is_retained_and_ocr_recovers(self):
        self.prepare(image_backed_pdf());text=native_pdf_page(str(self.pdf),1)['text'].replace('5000','500')
        with self.layout_boundary(text) as seen:result=self.execute()
        self.assertEqual(result['accepted_stage'],'ocr');self.assertEqual(seen,['layout','ocr'])
        layout=next(r for r in result['worker_outcomes'] if r['stage']=='layout')
        self.assertNotEqual(layout['outcome'],'accepted')
        with self.repo.connection() as db:
            body=json.loads(db.execute('SELECT payload FROM page_validation_candidates WHERE id=?',(layout['candidate_id'],)).fetchone()[0])
        self.assertIn('500 reais',body['text']);self.assertNotIn('5000',body['text']);self.assert_preserved()

    def test_unreadable_page_keeps_rejected_evidence_and_exhausts_without_models(self):
        writer=PdfWriter();writer.add_blank_page(width=612,height=792)
        # A nonempty but textless content stream cannot be accepted as a confirmed blank.
        page=writer.pages[0];stream=DecodedStreamObject();stream.set_data(b'q Q')
        page[NameObject('/Contents')]=writer._add_object(stream);output=io.BytesIO();writer.write(output)
        self.prepare(output.getvalue())
        with self.layout_boundary(unavailable=True),self.assertRaisesRegex(ValueError,'CPU fallbacks exhausted'):self.execute()
        receipt=self.receipt();self.assertEqual(receipt['resolution'],'cpu_fallbacks_exhausted')
        self.assertTrue(all(a['result']['outcome']!='accepted' for a in receipt['attempts']))
        self.assert_preserved()

    def test_completed_replay_and_commit_before_checkpoint_do_not_duplicate(self):
        self.prepare(image_backed_pdf())
        with self.layout_boundary(unavailable=True):first=self.execute()
        before=self.counts();state=self.receipt();state['attempts'][-1].pop('result');state.pop('resolution')
        (self.root/'pdf-workflow.json').write_text(json.dumps(state))
        with self.layout_boundary(unavailable=True) as seen:second=self.execute()
        self.assertEqual(self.counts(),before);self.assertEqual(first,second);self.assertEqual(seen,[])
        self.assert_preserved()

    def test_completed_resume_does_not_repeat_native_extraction(self):
        self.prepare(image_backed_pdf())
        with self.layout_boundary(unavailable=True):first=self.execute()
        before=self.counts()
        with patch('app.pdf_text.native_pdf_page',side_effect=AssertionError('Repeated native extraction')):
            second=self.execute()
        self.assertEqual(second,first);self.assertEqual(self.counts(),before)
        self.assert_preserved()

    def test_resume_rejects_missing_native_witness_without_reextracting(self):
        self.prepare(edition_pdf([['Documento oficial com informacoes suficientes para leitura nativa e verificacao.']]))
        self.execute();before=self.counts();state=self.receipt();state['native_id']='missing-witness'
        (self.root/'pdf-workflow.json').write_text(json.dumps(state))
        with patch('app.pdf_text.native_pdf_page',side_effect=AssertionError('Repeated native extraction')):
            with self.assertRaisesRegex(ValueError,'native witness is missing'):self.execute()
        self.assertEqual(self.counts(),before)

    def test_resume_rejects_native_text_fingerprint_mismatch(self):
        self.prepare(edition_pdf([['Documento oficial com informacoes suficientes para leitura nativa e verificacao.']]))
        self.execute();before=self.counts();state=self.receipt();state['inputs']['native_text_sha256']='0'*64
        (self.root/'pdf-workflow.json').write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError,'native witness does not match'):self.execute()
        self.assertEqual(self.counts(),before)

    def test_resume_cannot_reuse_native_witness_from_another_document(self):
        from app.page_validation_store import retain_candidate
        self.prepare(edition_pdf([['Documento oficial com informacoes suficientes para leitura nativa e verificacao.']]))
        self.execute();state=self.receipt();other=self.document(b'%PDF-1.4\nother public document\n%%EOF\n')
        with self.repo.connection() as db:
            state['native_id']=retain_candidate(db,other['sha256'],1,'native',
                {'page':1,'text':'Different document evidence'},'v12-other-document','a'*64)
        before=self.counts();(self.root/'pdf-workflow.json').write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError,'belongs to different evidence'):self.execute()
        self.assertEqual(self.counts(),before)

    def test_extraction_dependency_can_recover_after_all_cpu_stages_were_refused(self):
        self.prepare(image_backed_pdf());text=native_pdf_page(str(self.pdf),1)['text']
        with self.layout_boundary(unavailable=True,ocr_text='Bad cached output'),self.assertRaisesRegex(ValueError,'CPU fallbacks exhausted'):
            self.execute()
        before=self.receipt();bad=next(a for a in before['attempts'] if a['name']=='ocr')
        self.assertNotEqual(bad['result']['outcome'],'accepted')
        with self.layout_boundary(text) as seen:result=self.execute()
        self.assertEqual(result['accepted_stage'],'layout');self.assertEqual(seen,['layout'])
        self.assertIn(bad['result']['decision_id'],[row['decision_id'] for row in result['worker_outcomes']])
        self.assert_preserved()

    def test_worker_failure_is_queued_and_resumes_same_request(self):
        self.prepare(edition_pdf([['Documento oficial com informacoes suficientes para leitura nativa e verificacao.']]))
        original=subprocess.Popen
        def fail_supervisor(command,*args,**kwargs):
            if isinstance(command,list) and len(command)>2 and command[2]=='app.ingestion_supervisor':
                command=[sys.executable,'-c','raise SystemExit(1)']
            return original(command,*args,**kwargs)
        with patch('subprocess.Popen',side_effect=fail_supervisor),self.assertRaises(ExtractionError):self.execute()
        attempt=self.receipt()['attempts'][0];request=attempt['request_id']
        with self.repo.connection() as db:
            job=db.execute("SELECT state,lease_token FROM worker_jobs WHERE job_key=?",('page-validation:'+request,)).fetchone()
            self.assertEqual((job['state'],job['lease_token']),('queued',None))
            db.execute('UPDATE worker_jobs SET available_at=0 WHERE job_key=?',('page-validation:'+request,))
        result=self.execute();self.assertEqual(result['accepted_stage'],'native')
        self.assertEqual(self.receipt()['attempts'][0]['request_id'],request);self.assert_preserved()

    def test_changed_policy_checkpoint_is_not_reused(self):
        self.prepare(edition_pdf([['Documento oficial com informacoes suficientes para leitura nativa e verificacao.']]))
        self.execute();before=self.counts()
        with patch.dict(os.environ,{'DENTRO_OCR_LANGUAGES':'eng'}),self.assertRaisesRegex(ValueError,'policy changed'):self.execute()
        self.assertEqual(self.counts(),before)

    def test_required_policy_change_cannot_reuse_old_accepted_receipt(self):
        from app.page_validation_store import retain_policy
        self.prepare(edition_pdf([['Documento oficial com informacoes suficientes para leitura nativa e verificacao.']]))
        self.execute();before=self.counts()
        with self.repo.connection() as db:
            policy=retain_policy(db,'stricter-policy','a'*64,'fixture')
            db.execute('UPDATE page_validation_requirements SET policy_id=? WHERE document_sha256=?',(policy,self.doc['sha256']))
        with self.assertRaisesRegex(ValueError,'different validation policy'):self.execute()
        self.assertEqual(self.counts(),before)

    def test_dependency_wait_is_retained_and_resumes_without_duplicate_candidates(self):
        self.prepare(image_backed_pdf());binary=self.root/'validation-bin';binary.mkdir()
        for name in ('pdftotext','pdftoppm'):(binary/name).symlink_to('/usr/bin/'+name)
        original=subprocess.Popen
        def unavailable_validation_ocr(command,*args,**kwargs):
            if isinstance(command,list) and len(command)>2 and command[2]=='app.ingestion_supervisor':
                script='import os,runpy;os.environ["PATH"]='+repr(str(binary))+';runpy.run_module("app.ingestion_supervisor",run_name="__main__")'
                command=[sys.executable,'-c',script]
            return original(command,*args,**kwargs)
        with self.layout_boundary(unavailable=True),patch('subprocess.Popen',side_effect=unavailable_validation_ocr),self.assertRaisesRegex(ValueError,'awaits dependency'):
            self.execute()
        attempt=self.receipt()['attempts'][-1];self.assertEqual(attempt['waiting'],'waiting_dependency')
        with self.repo.connection() as db:
            job=db.execute('SELECT state,attempts,lease_token FROM worker_jobs WHERE job_key=?',('page-validation:'+attempt['request_id'],)).fetchone()
            self.assertEqual((job['state'],job['attempts'],job['lease_token']),('queued',0,None))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions WHERE candidate_id=?',(attempt['candidate_id'],)).fetchone()[0],0)
            db.execute('UPDATE worker_jobs SET available_at=0 WHERE job_key=?',('page-validation:'+attempt['request_id'],))
        with self.layout_boundary(unavailable=True) as seen:result=self.execute()
        self.assertEqual(seen,[]);self.assertEqual(result['accepted_stage'],'ocr');self.assert_preserved()

    def test_foreign_validation_job_is_not_claimed(self):
        from app.page_validation_jobs import enqueue_validation
        from tools.validate_page_validation_upgrade import retained_document
        from tools.v12_pdf_workflow import PdfWorkflow
        self.prepare(image_backed_pdf());native=native_pdf_page(str(self.pdf),1)
        document,page,legacy,_=retained_document(self.application,self.root)
        workflow=PdfWorkflow(self.application,self.urls['validator'],self.root,document,page,legacy,native)
        candidate=workflow.candidate('native',{**native,'text':'Other retained work.'},'other')
        snapshot={'selection_generation':0,'native_candidate_id':workflow.state['native_id'],'document':document,
            'record_key':'retained','record_revision':1}
        enqueue_validation(self.application,candidate,workflow.state['policy_id'],snapshot,workflow.state['fence'],workflow.state['source'])
        with self.assertRaisesRegex(ValueError,'Other validation work'):self.execute()
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_validation' AND state='queued' AND attempts=0").fetchone()[0],2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)

    def test_advanced_request_cannot_reuse_older_commit(self):
        self.prepare(edition_pdf([['Documento oficial com informacoes suficientes para leitura nativa e verificacao.']]))
        self.execute();before=self.counts();request=self.receipt()['attempts'][-1]['request_id']
        with self.repo.connection() as db:
            db.execute('UPDATE page_validation_requests SET generation=generation+1 WHERE id=?',(request,))
        with self.assertRaisesRegex(ValueError,'no claimable job'):self.execute()
        self.assertEqual(self.counts(),before);self.assertNotEqual(self.receipt()['resolution'],'verified')

    @unittest.skipUnless(os.environ.get('DENTRO_V12_OFFICIAL_PDF'),'Retained original public PDF not supplied')
    def test_original_pdf_legacy_bridge_reads_only_selected_ocr_without_extraction(self):
        from app.document_pipeline import stored_document
        from app.pdf_refresh import refresh_pdf_text
        self.prepare(Path(os.environ['DENTRO_V12_OFFICIAL_PDF']).read_bytes())
        result=self.execute()
        restored=result['worker_outcomes'][-1]
        with self.repo.connection() as db:
            candidate=json.loads(db.execute('SELECT payload FROM page_validation_candidates WHERE id=?',
                (restored['candidate_id'],)).fetchone()[0])
        with patch('app.pdf_refresh._extract_archive',side_effect=AssertionError('Repeated extraction')):
            for document in (stored_document(self.application,self.doc['sha256']),
                             refresh_pdf_text(self.doc,extract=True,repo=self.application)):
                self.assertEqual(document['pages'][0]['text'],candidate['text'])
                self.assertEqual(document['pages'][0]['validation']['decision_id'],restored['decision_id'])
                self.assertEqual(document['status'],'extracted_partial')
        self.assert_preserved()

    @unittest.skipUnless(os.environ.get('DENTRO_V12_OFFICIAL_PDF'),'Retained original public PDF not supplied')
    def test_original_image_heavy_pdf_recovers_through_real_cpu_engines(self):
        self.prepare(Path(os.environ['DENTRO_V12_OFFICIAL_PDF']).read_bytes())
        result=self.execute()
        self.assertIn(result['accepted_stage'],('layout','ocr'))
        self.assertEqual(result['worker_outcomes'][1]['outcome'],'rejected')
        self.assert_preserved()

    @unittest.skipUnless(os.environ.get('DENTRO_V12_LAYOUT_CANDIDATE') and os.environ.get('DENTRO_V12_OFFICIAL_PDF'),
        'Original PDF and recorded real Docling output not supplied')
    def test_real_docling_output_is_validated_before_ocr_recovery(self):
        self.prepare(Path(os.environ['DENTRO_V12_OFFICIAL_PDF']).read_bytes())
        candidate=json.loads(Path(os.environ['DENTRO_V12_LAYOUT_CANDIDATE']).read_text())
        with self.layout_boundary(candidate=candidate) as seen:result=self.execute()
        self.assertEqual(seen,['layout','ocr']);self.assertEqual(result['accepted_stage'],'ocr')
        layout=next(row for row in result['worker_outcomes'] if row['stage']=='layout')
        self.assertNotEqual(layout['outcome'],'accepted');self.assert_preserved()
