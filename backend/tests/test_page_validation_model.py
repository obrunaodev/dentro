"""Exercise model and retained-cache ingress through real queued validation."""
import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_storage import transaction
from app.ingestion_work import repair_association_jobs
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_resource_model import resource_model_page
from app.page_validation_model import dispatch_model_validation_results
from app.ingestion_gazette_repair import schedule_vision_repair,vision_gazette_page
from app.document_quality import POLICY_VERSION
import test_page_validation_ingress as ingress
from test_ingestion_gazette import GazetteAssertions
import test_ingestion_contracts as contracts


class ModelIngressTest(unittest.TestCase):
    repository=contracts.IngestionContractsTest.repository
    setUp=ingress.PublicCpuIngressTest.setUp
    setUpBase=contracts.IngestionContractsTest.setUp
    prepare=ingress.PublicCpuIngressTest.prepare
    record=ingress.PublicCpuIngressTest.record
    retain=ingress.PublicCpuIngressTest.retain
    job=ingress.PublicCpuIngressTest.job
    workspace=ingress.PublicCpuIngressTest.workspace
    pending=ingress.PublicCpuIngressTest.pending
    downloaded=ingress.PublicCpuIngressTest.downloaded
    validator=ingress.PublicCpuIngressTest.validator

    def cached_resource(self,text=None,blank=False):
        if blank:
            from app.ingestion_downloads import download_owned_resource
            from app.ingestion_resource_handoffs import materialize_resource
            from test_ingestion_gazette import edition_pdf
            _,job=self.pending()
            with patch('app.ingestion_downloads.fetch',return_value=edition_pdf([['x']])):
                download_owned_resource(self.repo,job)
            materialize_resource(self.repo,self.queue.claim(['ingestion_materialize']))
            with self.repo.connection() as db:
                association=dict(db.execute('SELECT * FROM contest_resources').fetchone())
        else:
            association=self.downloaded()
        reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'],lease_seconds=180))
        # Legacy cache is untrusted input, deliberately carrying forged acceptance claims.
        with self.repo.connection() as db:
            native=db.execute("SELECT digest,payload FROM document_page_versions WHERE stage='native'").fetchone()
            payload=json.loads(native['payload'])
            if blank:
                for stage in ('layout','ocr'):
                    db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                        (native['digest'],1,stage,POLICY_VERSION,json.dumps(payload),json.dumps({'accepted':False}),1))
            page={'page':1,'text':payload['text'] if text is None else text,'model':'retained-fixture',
                  'uncertain':False,'independent_verification':True,'validation':{'accepted':True}}
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (native['digest'],1,'vision',POLICY_VERSION,json.dumps(page),json.dumps({'accepted':True}),1))
        # The production scheduler may adopt retained model text while native validation is outstanding.
        with transaction(self.repo) as db:
            from app.ingestion_resources import immutable_input
            from app.ingestion_resource_model import schedule_resource_model
            current=db.execute('SELECT * FROM contest_resources WHERE id=?',(association['id'],)).fetchone()
            target=json.loads(current['desired_input'])
            target={**target,**immutable_input(db,current['resource_key'],target['semantic_generation'])}
            schedule_resource_model(db,self.repo,current,target)
        return association,page

    def retained_resource(self,body,number,page):
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_resource_handoffs import materialize_resource
        from app.ingestion_resources import immutable_input
        from app.ingestion_pdf import archived_pdf_path
        from app.pdf_text import native_pdf_page
        from app.page_validation_ingress import prepare_cpu_validation,require_cpu_policy
        from app.ingestion_resource_model import schedule_resource_model
        from pypdf import PdfReader
        _,download=self.pending()
        with patch('app.ingestion_downloads.fetch',return_value=body):
            download_owned_resource(self.repo,download)
        materialize_resource(self.repo,self.queue.claim(['ingestion_materialize']))
        runtime=prepare_cpu_validation()
        with transaction(self.repo) as db:
            association=db.execute('SELECT * FROM contest_resources').fetchone()
            target=json.loads(association['desired_input'])
            target={**target,**immutable_input(db,association['resource_key'],target['semantic_generation'])}
            digest=target['document']['sha256']
            path=archived_pdf_path(target['document'])
            native=native_pdf_page(path,number)
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)',(digest,POLICY_VERSION,len(PdfReader(path).pages)))
            for stage,content in (('native',native),('layout',native),('ocr',native),('vision',page)):
                if content is None:
                    continue
                db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                    (digest,number,stage,POLICY_VERSION,json.dumps(content),json.dumps({'accepted':False,'reason':'old_rejection'}),1))
            require_cpu_policy(db,digest,runtime)
            schedule_resource_model(db,self.repo,association,target)
            return association,target

    def test_correct_retained_text_is_accepted_only_by_real_validator(self):
        from test_ingestion_gazette import edition_pdf
        text='Concurso publico com cargos de tecnologia da informacao e remuneracao de 5000 reais.'
        page={'page':1,'text':text,'model':'retained-fixture','uncertain':False,'independent_verification':True}
        association,target=self.retained_resource(edition_pdf([[text]]),1,page)
        job=self.model_job()
        with patch('app.document_stages.request_vision_transcription',side_effect=AssertionError('cache must avoid GPU')):
            self.assertEqual(resource_model_page(self.repo,job).outcome,'waiting_page_validation')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_selections').fetchone()[0],0)
        self.assertEqual(self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180)).outcome,'succeeded')
        self.assertEqual(dispatch_model_validation_results(self.repo),1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT outcome FROM page_validation_decisions').fetchone()[0],'accepted')
            self.assertEqual(db.execute('SELECT last_error FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()[0],'model_validated')
        repair_association_jobs(self.repo,source_ids={self.source})
        self.assertIsNone(self.model_job())
        self.assertEqual(reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'],lease_seconds=180)).outcome,'succeeded')

    def negative_model(self):
        from test_ingestion_gazette import edition_pdf
        page={'page':1,'text':'Unsupported payment 999999 and imaginary terms for this concurso.',
              'model':'retained-fixture','uncertain':False}
        association,target=self.retained_resource(edition_pdf([['x']]),1,page)
        job=self.model_job()
        resource_model_page(self.repo,job)
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        dispatch_model_validation_results(self.repo)
        return association,target,job

    def test_explicit_retry_calls_model_and_keeps_old_rejection(self):
        association,target,job=self.negative_model()
        self.assertTrue(self.queue.retry(job['id']))
        retried=self.model_job()
        with patch.dict(os.environ,{'DENTRO_VISION_URL':'http://unused','DENTRO_VISION_MODEL':'fixture'}), \
                patch('app.document_stages.request_vision_transcription',return_value={
                    'text':'Different unsupported payment 123456 and fictional appointment details.','uncertain':False}) as model:
            self.assertEqual(resource_model_page(self.repo,retried).outcome,'waiting_page_validation')
            model.assert_called_once()
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM page_validation_candidates WHERE stage='vision'").fetchone()[0],2)
            self.assertGreaterEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],3)
            self.assertEqual(db.execute('SELECT attempts FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()[0],1)
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        self.assertEqual(dispatch_model_validation_results(self.repo),1)
        repair_association_jobs(self.repo,source_ids={self.source})
        self.assertIsNone(self.model_job())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],2)

    def test_revoked_permission_during_inference_cannot_checkpoint(self):
        from app.ingestion_routes import RouteChanged
        association,target,job=self.negative_model()
        self.queue.retry(job['id'])
        retried=self.model_job()
        def revoke(*args):
            with self.repo.connection() as db:
                db.execute('UPDATE ingestion_resource_grants SET active=0')
            return {'text':'New output which must not be committed.','uncertain':False}
        with patch.dict(os.environ,{'DENTRO_VISION_URL':'http://unused','DENTRO_VISION_MODEL':'fixture'}), \
                patch('app.document_stages.request_vision_transcription',side_effect=revoke),self.assertRaises(RouteChanged):
            resource_model_page(self.repo,retried)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],1)

    def test_fresh_model_uses_bounded_crop_retries_after_cpu_failure(self):
        from test_ingestion_gazette import edition_pdf
        from app.worker import process_job
        self.retained_resource(edition_pdf([['x']]),1,None)
        # The scheduler validates retained OCR first, rather than trusting its legacy rejection.
        first=self.queue.claim(['ingestion_validation'],lease_seconds=180)
        self.assertIsNotNone(first)
        self.validator(first)
        self.assertEqual(reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'],lease_seconds=180)).outcome,'waiting')
        repair_association_jobs(self.repo,source_ids={self.source})
        job=self.model_job()
        self.assertIsNotNone(job)
        self.assertFalse(job['payload']['cached_only'])
        def response(base,payload,*args):
            item={'message':{'content':json.dumps({'text':'Unsupported payment 999999 and fictional official claims.','uncertain':False})}}
            if 'requests' in payload:
                return json.dumps({'results':[{'response':item} for _ in payload['requests']]})
            return json.dumps(item)
        with patch.dict(os.environ,{'DENTRO_VISION_URL':'http://unused','DENTRO_VISION_MODEL':'fixture','DENTRO_VISION_VERIFY_REGIONS':'1'}), \
                patch('app.document_stages._request_vision',side_effect=response) as model:
            for parts in (1,2,4):
                self.assertEqual(job['payload'].get('vision_parts',{}).get('1',1),parts)
                self.assertEqual(process_job(self.repo,self.queue,job,'/unused/catalog.json'),'waiting_page_validation')
                self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
                self.assertEqual(dispatch_model_validation_results(self.repo),1)
                job=self.model_job()
            self.assertIsNone(job)
            self.assertEqual(model.call_count,4)
        with self.repo.connection() as db:
            row=db.execute("SELECT state,attempts FROM worker_jobs WHERE kind='ingestion_resource_vision'").fetchone()
            self.assertEqual((row['state'],row['attempts']),('dead',3))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],4)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM page_validation_candidates WHERE stage='vision'").fetchone()[0],3)
        repair_association_jobs(self.repo,source_ids={self.source})
        self.assertIsNone(self.model_job())

    def test_explicit_cached_retry_keeps_bounded_crop_refinement(self):
        association,target,previous=self.negative_model()
        self.queue.retry(previous['id'])
        job=self.model_job()
        def response(base,payload,*args):
            item={'message':{'content':json.dumps({'text':'Different unsupported payment 123456 and fictional official claims.','uncertain':False})}}
            if 'requests' in payload:
                return json.dumps({'results':[{'response':item} for _ in payload['requests']]})
            return json.dumps(item)
        with patch.dict(os.environ,{'DENTRO_VISION_URL':'http://unused','DENTRO_VISION_MODEL':'fixture','DENTRO_VISION_VERIFY_REGIONS':'1'}), \
                patch('app.document_stages._request_vision',side_effect=response) as model:
            for parts in (1,2,4):
                self.assertTrue(job['payload']['explicit_vision_retry'])
                self.assertEqual(job['payload'].get('vision_parts',{}).get('1',1),parts)
                self.assertEqual(resource_model_page(self.repo,job).outcome,'waiting_page_validation')
                self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
                self.assertEqual(dispatch_model_validation_results(self.repo),1)
                job=self.model_job()
            self.assertIsNone(job)
            self.assertEqual(model.call_count,4)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],4)
            self.assertGreaterEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],4)
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?',(previous['id'],)).fetchone()[0],'dead')

    def test_invalid_model_response_exhausts_attempts_without_losing_evidence(self):
        from app.worker import process_job
        from pathlib import Path
        from app.ingestion_pdf import archived_pdf_path
        association,target,job=self.negative_model()
        self.queue.retry(job['id'])
        with patch.dict(os.environ,{'DENTRO_VISION_URL':'http://unused','DENTRO_VISION_MODEL':'fixture'}), \
                patch('app.document_stages._request_vision',return_value='invalid-json') as model:
            for _ in range(job['max_attempts']):
                with self.repo.connection() as db:
                    db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?',(job['id'],))
                retried=self.model_job()
                self.assertIsNotNone(retried)
                self.assertEqual(process_job(self.repo,self.queue,retried,'/unused/catalog.json'),'retry')
            self.assertEqual(model.call_count,job['max_attempts'])
        self.assertIsNone(self.model_job())
        repair_association_jobs(self.repo,source_ids={self.source})
        self.assertIsNone(self.model_job())
        with self.repo.connection() as db:
            row=db.execute('SELECT state,attempts FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()
            self.assertEqual((row['state'],row['attempts']),('dead',job['max_attempts']))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],1)
        self.assertTrue(Path(archived_pdf_path(target['document'])).is_file())

    def test_missing_model_configuration_defers_without_spending_retry(self):
        association,target,job=self.negative_model()
        self.queue.retry(job['id'])
        retried=self.model_job()
        with patch.dict(os.environ,{'DENTRO_VISION_URL':'http://unused','DENTRO_VISION_MODEL':''}), \
                patch('app.document_stages._request_vision',side_effect=AssertionError('unconfigured model')):
            self.assertEqual(resource_model_page(self.repo,retried).outcome,'waiting_vision_dependency')
        with self.repo.connection() as db:
            row=db.execute('SELECT state,attempts,last_error FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()
            self.assertEqual((row['state'],row['attempts'],row['last_error']),('queued',0,'vision_model_missing'))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],1)

    def test_checkpoint_failure_rolls_back_history_cache_request_and_ack(self):
        from test_ingestion_gazette import edition_pdf
        page={'page':1,'text':'Untrusted retained transcription with 5000 reais.','model':'fixture','uncertain':False}
        self.retained_resource(edition_pdf([['x']]),1,page)
        job=self.model_job()
        with self.repo.connection() as db:
            if hasattr(db,'raw'):
                from psycopg.errors import CheckViolation
                expected=CheckViolation
                db.execute("""CREATE FUNCTION fail_model_ack() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN IF NEW.kind='ingestion_resource_vision' AND NEW.state='succeeded' THEN
                    RAISE EXCEPTION 'test model checkpoint crash' USING ERRCODE='23514'; END IF; RETURN NEW; END; $$""")
                db.execute('CREATE TRIGGER fail_model_ack BEFORE UPDATE ON worker_jobs FOR EACH ROW EXECUTE FUNCTION fail_model_ack()')
            else:
                import sqlite3
                expected=sqlite3.IntegrityError
                db.execute("""CREATE TRIGGER fail_model_ack BEFORE UPDATE ON worker_jobs
                    WHEN NEW.kind='ingestion_resource_vision' AND NEW.state='succeeded'
                    BEGIN SELECT RAISE(ABORT,'test model checkpoint crash'); END""")
        with self.assertRaises(expected):
            resource_model_page(self.repo,job)
        with self.repo.connection() as db:
            for table in ('page_validation_model_history','page_validation_requests','page_validation_candidates'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()[0],'running')
            self.assertEqual(json.loads(db.execute("SELECT payload FROM document_page_versions WHERE stage='vision'").fetchone()[0]),page)

    def test_policy_change_during_model_call_cannot_commit_output(self):
        from app.ingestion_routes import RouteChanged
        from app.page_validation_store import retain_policy
        association,target,job=self.negative_model()
        self.queue.retry(job['id'])
        retried=self.model_job()
        def change_policy(*args):
            with self.repo.connection() as db:
                policy=retain_policy(db,'new-validator','a'*64,'new-dependencies')
                db.execute('UPDATE page_validation_requirements SET policy_id=?',(policy,))
            return {'text':'New output which must not be committed.','uncertain':False}
        with patch.dict(os.environ,{'DENTRO_VISION_URL':'http://unused','DENTRO_VISION_MODEL':'fixture'}), \
                patch('app.document_stages.request_vision_transcription',side_effect=change_policy),self.assertRaises(RouteChanged):
            resource_model_page(self.repo,retried)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],2)

    def test_modified_pdf_cannot_authorize_retained_text(self):
        from pathlib import Path
        from test_ingestion_gazette import edition_pdf
        from app.ingestion_pdf import archived_pdf_path
        page={'page':1,'text':'Original document salary of 5000 reais and official vacancy information.',
              'model':'fixture','uncertain':False}
        association,target=self.retained_resource(edition_pdf([[page['text']]]),1,page)
        resource_model_page(self.repo,self.model_job())
        path=Path(archived_pdf_path(target['document']))
        path.write_bytes(path.read_bytes()+b'changed')
        validation=self.queue.claim(['ingestion_validation'],lease_seconds=180)
        self.assertEqual(self.validator(validation).outcome,'waiting_dependency')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_selections').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],2)

    def test_expired_cached_job_retains_original_cache_without_new_history(self):
        from app.job_queue import LeaseLost
        from test_ingestion_gazette import edition_pdf
        page={'page':1,'text':'Original retained transcription with 5000 reais.','model':'fixture','uncertain':False}
        self.retained_resource(edition_pdf([['x']]),1,page)
        job=self.model_job()
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?',(job['id'],))
        with self.assertRaises(LeaseLost):
            resource_model_page(self.repo,job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],0)
            self.assertEqual(json.loads(db.execute("SELECT payload FROM document_page_versions WHERE stage='vision'").fetchone()[0]),page)

    @unittest.skipUnless(os.environ.get('DENTRO_OFFICIAL_PAGE65_PDF'),'Original PDF not supplied')
    def test_original_page65_retained_output_passes_production_model_handoff(self):
        from pathlib import Path
        data=json.loads(Path(os.environ['DENTRO_OFFICIAL_PAGE65_RESPONSE']).read_text())
        page=data['page']
        self.retained_resource(Path(os.environ['DENTRO_OFFICIAL_PAGE65_PDF']).read_bytes(),65,page)
        self.assertEqual(resource_model_page(self.repo,self.model_job()).outcome,'waiting_page_validation')
        self.assertEqual(self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=240)).outcome,'succeeded')
        with self.repo.connection() as db:
            decision=db.execute('SELECT outcome,reason,result FROM page_validation_decisions').fetchone()
            self.assertEqual(decision['outcome'],'accepted',dict(decision))
            self.assertEqual(decision['reason'],'url_continuation_verified')
            proof=json.loads(decision['result'])
            self.assertIn('independent_ocr',proof)
            self.assertIn('url_continuation_proof',proof)

    def model_job(self):
        return self.queue.claim(['ingestion_resource_vision'],lease_seconds=180)

    def test_cache_handoff_is_atomic_idempotent_and_preserves_rejected_claims(self):
        association,page=self.cached_resource()
        # A pending native request is correctly prioritized; settle it before cache fallback.
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        self.assertIsNone(self.model_job())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],0)
        repair_association_jobs(self.repo,source_ids={self.source})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],1)

    def test_literal_handoff_ignores_forged_acceptance_and_retains_history(self):
        association,page=self.cached_resource('Invented payment 999999 and completely unsupported official claims.',blank=True)
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        repair_association_jobs(self.repo,source_ids={self.source})
        job=self.model_job()
        self.assertIsNotNone(job)
        result=resource_model_page(self.repo,job)
        self.assertEqual(result.outcome,'waiting_page_validation')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT MIN(created_at) FROM page_validation_model_history').fetchone()[0],1)
            candidate=json.loads(db.execute("SELECT payload FROM page_validation_candidates WHERE stage='vision'").fetchone()[0])
            self.assertNotIn('independent_verification',candidate)
            self.assertNotIn('validation',candidate)
            self.assertFalse(json.loads(db.execute("SELECT validation FROM document_page_versions WHERE stage='vision'").fetchone()[0])['accepted'])
        pending=self.queue.claim(['ingestion_validation'],lease_seconds=180)
        self.assertIsNotNone(pending)
        self.validator(pending)
        dispatch_model_validation_results(self.repo)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],2)
            row=db.execute('SELECT state FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()
            self.assertEqual(row['state'],'dead')
        self.assertTrue(self.queue.retry(job['id']))
        retried=self.model_job()
        self.assertTrue(retried['payload']['explicit_vision_retry'])
        self.assertEqual(dispatch_model_validation_results(self.repo),0)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class ModelIngressPostgresTest(ModelIngressTest):
    repository=contracts.IngestionPostgresTest.repository
    validator=ingress.PublicCpuIngressPostgresTest.validator


class GazetteModelIngressTest(unittest.TestCase):
    repository=contracts.IngestionContractsTest.repository
    setUp=ingress.PublicCpuIngressTest.setUp
    setUpBase=contracts.IngestionContractsTest.setUp
    prepare=GazetteAssertions.prepare
    run_turn=GazetteAssertions.run_turn
    validator=ingress.PublicCpuIngressTest.validator

    def retained_gazette(self,cache=True):
        self.prepare([['x']])
        with patch.dict(os.environ,{'DENTRO_PAGE_VALIDATION_MODE':'legacy'}):
            self.run_turn()
        from app.page_validation_ingress import require_cpu_policy,prepare_cpu_validation
        runtime=prepare_cpu_validation()
        with transaction(self.repo) as db:
            index=dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?',(self.index,)).fetchone())
            edition=json.loads(index['payload'])
            page={'page':1,'text':'Invented official payment 999999 reais with unsupported claims.',
                  'model':'retained-fixture','uncertain':False,'independent_verification':True}
            if cache:
                db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                    (edition['document']['sha256'],1,'vision',POLICY_VERSION,json.dumps(page),json.dumps({'accepted':True}),1))
            else:
                for stage in ('layout','ocr'):
                    db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                        (edition['document']['sha256'],1,stage,POLICY_VERSION,json.dumps({'page':1,'text':'x'}),json.dumps({'accepted':False}),1))
            require_cpu_policy(db,edition['document']['sha256'],runtime)
            queued=schedule_vision_repair(db,self.repo,index,edition)
            self.assertEqual(queued is not None,cache)
            self.assertIsNone(schedule_vision_repair(db,self.repo,index,edition))
        return index,edition

    def test_gazette_cached_output_is_validated_without_gpu_and_not_rescheduled(self):
        index,edition=self.retained_gazette()
        job=self.queue.claim(['ingestion_gazette_vision'],lease_seconds=180)
        with patch('app.document_stages.request_vision_transcription',side_effect=AssertionError('cache must avoid GPU')):
            self.assertEqual(vision_gazette_page(self.repo,job).outcome,'waiting_page_validation')
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        dispatch_model_validation_results(self.repo)
        with transaction(self.repo) as db:
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()[0],'dead')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],2)
            self.assertIsNone(schedule_vision_repair(db,self.repo,index,edition))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],1)

    def test_gazette_fresh_model_waits_for_real_cpu_failure_then_queues_validation(self):
        index,edition=self.retained_gazette(cache=False)
        self.assertIsNone(self.queue.claim(['ingestion_gazette_vision']))
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        with transaction(self.repo) as db:
            self.assertIsNotNone(schedule_vision_repair(db,self.repo,index,edition))
        job=self.queue.claim(['ingestion_gazette_vision'],lease_seconds=180)
        with patch.dict(os.environ,{'DENTRO_VISION_URL':'http://unused','DENTRO_VISION_MODEL':'fixture'}), \
                patch('app.document_stages.request_vision_transcription',return_value={
                    'text':'Unsupported payment 999999 and fictional official claims.','uncertain':False}) as model:
            self.assertEqual(vision_gazette_page(self.repo,job).outcome,'waiting_page_validation')
            model.assert_called_once()
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        dispatch_model_validation_results(self.repo)
        with transaction(self.repo) as db:
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()[0],'dead')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],2)
            self.assertIsNone(schedule_vision_repair(db,self.repo,index,edition))

    def test_changed_policy_cannot_reuse_old_cache_job(self):
        index,edition=self.retained_gazette()
        job=self.queue.claim(['ingestion_gazette_vision'],lease_seconds=180)
        from app.page_validation_store import retain_policy
        from app.ingestion_routes import RouteChanged
        with self.repo.connection() as db:
            policy=retain_policy(db,'different-validator','a'*64,'different-dependencies')
            db.execute('UPDATE page_validation_requirements SET policy_id=?',(policy,))
        with self.assertRaises(RouteChanged):
            vision_gazette_page(self.repo,job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_model_history').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],0)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class GazetteModelIngressPostgresTest(GazetteModelIngressTest):
    repository=contracts.IngestionPostgresTest.repository
    validator=ingress.PublicCpuIngressPostgresTest.validator


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class ModelHistoryPermissionsTest(unittest.TestCase):
    def test_application_can_append_but_cannot_rewrite_model_history(self):
        import psycopg
        import test_page_validation_jobs as jobs
        fixture=jobs.ValidationPostgresCommitTest('test_application_role_cannot_insert_decision')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with psycopg.connect(fixture.application_url,autocommit=True) as db:
            db.execute("INSERT INTO page_validation_model_history VALUES (%s,%s,1,'{}','{}',1)",('history','a'*64))
            for query in ("UPDATE page_validation_model_history SET payload='changed'",'DELETE FROM page_validation_model_history'):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute(query)
