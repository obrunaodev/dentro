"""Exercise real public extraction checkpoints and their trusted CPU validator handoff."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from app.ingestion_downloads import download_owned_resource
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_work import repair_association_jobs
from app.ingestion_page_plan import page_plan
from app.page_validation_worker import run_page_validation
from app.page_validation_ingress import handoff_cpu_pages,prepare_cpu_validation
from app.ingestion_storage import transaction
from app.ingestion_routes import RouteChanged,set_route
from app.job_queue import LeaseLost
from test_ingestion_gazette import edition_pdf
from test_ingestion_downloads import DownloadsAssertions
import test_ingestion_contracts as contracts


class PublicCpuIngressTest(unittest.TestCase):
    repository=contracts.IngestionContractsTest.repository
    setUpBase=contracts.IngestionContractsTest.setUp
    prepare=DownloadsAssertions.prepare
    record=DownloadsAssertions.record
    retain=DownloadsAssertions.retain
    job=DownloadsAssertions.job
    workspace=DownloadsAssertions.workspace
    pending=DownloadsAssertions.pending

    def setUp(self):
        self.setUpBase()
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env=patch.dict(os.environ,{'DENTRO_PAGE_VALIDATION_MODE':'current','DENTRO_DATA_DIR':directory.name})
        env.start()
        self.addCleanup(env.stop)

    def downloaded(self,pages=1):
        _,job=self.pending()
        body=edition_pdf([['Concurso publico com cargos de tecnologia da informacao e remuneracao de 5000 reais.']]*pages)
        with patch('app.ingestion_downloads.fetch',return_value=body):
            download_owned_resource(self.repo,job)
        materialize_resource(self.repo,self.queue.claim(['ingestion_materialize']))
        with self.repo.connection() as db:
            return dict(db.execute('SELECT * FROM contest_resources').fetchone())

    def validator(self,job):
        return run_page_validation(self.repo,job)

    def test_extraction_queues_once_waits_and_resumes_after_real_validation(self):
        association=self.downloaded()
        stage=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
        self.assertEqual(reconcile_pdf(self.repo,stage).outcome,'waiting')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_candidates').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT reason FROM contest_resources').fetchone()[0],'waiting_page_validation')
            digest=db.execute('SELECT document_sha256 FROM page_validation_candidates').fetchone()[0]
            self.assertEqual(page_plan(db,digest)['stage'],'waiting')
        repair_association_jobs(self.repo,source_ids={self.source})
        self.assertIsNone(self.queue.claim(['ingestion_reconcile']))
        validation=self.queue.claim(['ingestion_validation'],lease_seconds=180)
        self.assertEqual(self.validator(validation).outcome,'succeeded')
        repair_association_jobs(self.repo,source_ids={self.source})
        resumed=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
        self.assertIsNotNone(resumed)
        self.assertEqual(reconcile_pdf(self.repo,resumed).outcome,'succeeded')
        with self.repo.connection() as db:
            self.assertEqual(page_plan(db,digest)['stage'],'complete')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],1)
            row=db.execute('SELECT state,applied_generation,desired_generation FROM contest_resources').fetchone()
            self.assertEqual(row['state'],'idle')
            self.assertEqual(row['applied_generation'],row['desired_generation'])

    def test_lost_lease_rolls_back_cache_candidate_and_request(self):
        self.downloaded()
        stage=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
        from app.ingestion_controlled_process import run_controlled_process
        def expire(repo,job,turn,command):
            result=run_controlled_process(repo,job,turn,command)
            with repo.connection() as db:
                db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?',(job['id'],))
            return result
        with patch('app.ingestion_extraction.run_controlled_process',side_effect=expire),self.assertRaises(LeaseLost):
            reconcile_pdf(self.repo,stage)
        with self.repo.connection() as db:
            for table in ('document_page_versions','page_validation_candidates','page_validation_requests'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)

    def test_revoked_permission_after_compute_cannot_checkpoint(self):
        self.downloaded()
        stage=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
        from app.ingestion_controlled_process import run_controlled_process
        def revoke(repo,job,turn,command):
            result=run_controlled_process(repo,job,turn,command)
            with repo.connection() as db:
                db.execute('UPDATE ingestion_resource_grants SET active=0')
            return result
        with patch('app.ingestion_extraction.run_controlled_process',side_effect=revoke),self.assertRaises(RouteChanged):
            reconcile_pdf(self.repo,stage)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0],0)

    def test_policy_advance_during_compute_cannot_be_overwritten(self):
        self.downloaded()
        stage=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
        from app.ingestion_controlled_process import run_controlled_process
        from app.page_validation_store import retain_policy
        def advance(repo,job,turn,command):
            result=run_controlled_process(repo,job,turn,command)
            with repo.connection() as db:
                policy=retain_policy(db,'new-policy','d'*64,'test')
                db.execute('UPDATE page_validation_requirements SET policy_id=?',(policy,))
            return result
        with patch('app.ingestion_extraction.run_controlled_process',side_effect=advance),self.assertRaisesRegex(RouteChanged,'policy changed'):
            reconcile_pdf(self.repo,stage)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0],0)

    def test_missing_toolchain_defers_without_extracting_or_spending_an_attempt(self):
        self.downloaded()
        stage=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
        from app.worker import process_job
        # subprocess.run is the installed-tool discovery boundary, before any document child starts.
        with patch('app.page_validation_policy.subprocess.run',side_effect=FileNotFoundError('tesseract')):
            self.assertEqual(process_job(self.repo,self.queue,stage,'/unused/catalog.json'),'waiting_validation_dependency')
        with self.repo.connection() as db:
            row=db.execute('SELECT state,attempts,last_error FROM worker_jobs WHERE id=?',(stage['id'],)).fetchone()
            self.assertEqual((row['state'],row['attempts']),('queued',0))
            self.assertIn('toolchain unavailable',row['last_error'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0],0)

    def test_cached_legacy_pdf_bootstraps_in_bounded_batches_without_reextracting(self):
        association=self.downloaded(pages=9)
        with patch.dict(os.environ,{'DENTRO_PAGE_VALIDATION_MODE':'legacy'}):
            for _ in range(2):
                reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'],lease_seconds=180))
        from app.ingestion_work import request_association
        target=json.loads(association['desired_input'])
        request_association(self.repo,association['workspace_id'],association['resource_key'],'whole',
            {**target['context'],'policy_revision':99},{'reason':'new-qualified-processing-policy'},self.source)
        with patch('app.ingestion_extraction.run_controlled_process',side_effect=AssertionError('must reuse retained bytes')):
            self.assertEqual(reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'],lease_seconds=180)).outcome,'waiting')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],8)
        for _ in range(8):
            self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        repair_association_jobs(self.repo,source_ids={self.source})
        with patch('app.ingestion_extraction.run_controlled_process',side_effect=AssertionError('must reuse retained bytes')):
            self.assertEqual(reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'],lease_seconds=180)).outcome,'waiting')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],9)
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        repair_association_jobs(self.repo,source_ids={self.source})
        self.assertEqual(reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'],lease_seconds=180)).outcome,'succeeded')


    def test_semantic_layout_waits_for_its_own_decision(self):
        association=self.downloaded()
        reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'],lease_seconds=180))
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        from app.ingestion_resources import immutable_input
        from app.page_validation_ingress import association_validation_context,pin_cpu_policy
        from app.ingestion_page_plan import retain_page_batch
        runtime=prepare_cpu_validation()
        with transaction(self.repo) as db:
            target={**json.loads(association['desired_input']),**immutable_input(db,association['resource_key'],1)}
            digest=target['document']['sha256']
            self.assertEqual(page_plan(db,digest,[1])['stage'],'layout')
            content=json.loads(db.execute("SELECT payload FROM document_page_versions WHERE stage='native'").fetchone()[0])
            candidate={**content,'extraction_method':'docling','validation':{'accepted':True}}
            retain_page_batch(db,digest,'layout',{'total_pages':1,'pages':[candidate]})
            handoff_cpu_pages(db,self.repo,target['document'],association_validation_context(db,target),
                [{'stage':'layout','page':candidate}],pin_cpu_policy(db,digest,runtime))
            self.assertEqual(page_plan(db,digest,[1])['stage'],'waiting')
            self.assertEqual(page_plan(db,digest)['stage'],'complete')
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        with self.repo.connection() as db:
            self.assertEqual(page_plan(db,digest,[1])['stage'],'complete')

    def test_missing_native_is_visible_and_resumes_with_retained_layout(self):
        association=self.downloaded()
        from app.ingestion_resources import immutable_input
        from app.page_validation_ingress import association_validation_context
        from app.ingestion_page_plan import retain_page_batch
        from app.ingestion_pdf import archived_pdf_path
        from app.pdf_text import native_pdf_page
        runtime=prepare_cpu_validation()
        with self.repo.connection() as db:
            target={**json.loads(association['desired_input']),**immutable_input(db,association['resource_key'],1)}
        native=native_pdf_page(archived_pdf_path(target['document']),1)
        layout={**native,'extraction_method':'docling','validation':{'accepted':True}}
        digest=target['document']['sha256']
        with transaction(self.repo) as db:
            context=association_validation_context(db,target)
            retain_page_batch(db,digest,'layout',{'total_pages':1,'pages':[layout]})
            handoff_cpu_pages(db,self.repo,target['document'],context,[{'stage':'layout','page':layout}],runtime)
            self.assertEqual(db.execute('SELECT reason FROM page_validation_ingress_gaps').fetchone()[0],'native_evidence_missing')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],0)
            self.assertEqual(page_plan(db,digest)['stage'],'native')
        with transaction(self.repo) as db:
            retain_page_batch(db,digest,'native',{'total_pages':1,'pages':[{**native,'validation':{'accepted':True}}]})
            handoff_cpu_pages(db,self.repo,target['document'],context,[{'stage':'native','page':native}],runtime)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_ingress_gaps').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT c.stage FROM page_validation_requests r JOIN page_validation_candidates c ON c.id=r.candidate_id').fetchone()[0],'layout')
        self.assertEqual(self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180)).outcome,'succeeded')


    def test_checkpoint_crash_after_enqueue_rolls_back_the_entire_handoff(self):
        import sqlite3
        self.downloaded()
        job=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
        with self.repo.connection() as db:
            if hasattr(db,'raw'):
                from psycopg.errors import CheckViolation
                expected=CheckViolation
                db.execute("""CREATE FUNCTION fail_checkpoint() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN IF NEW.state='applied' THEN RAISE EXCEPTION 'test checkpoint crash' USING ERRCODE='23514';
                    END IF; RETURN NEW; END; $$""")
                db.execute('CREATE TRIGGER fail_checkpoint BEFORE UPDATE ON ingestion_executions FOR EACH ROW EXECUTE FUNCTION fail_checkpoint()')
            else:
                expected=sqlite3.IntegrityError
                db.execute("""CREATE TRIGGER fail_checkpoint BEFORE UPDATE ON ingestion_executions
                    WHEN NEW.state='applied' BEGIN SELECT RAISE(ABORT,'test checkpoint crash'); END""")
        with self.assertRaisesRegex(expected,'test checkpoint crash'):
            reconcile_pdf(self.repo,job)
        with self.repo.connection() as db:
            for table in ('document_page_versions','ingestion_pdf_metadata','page_validation_candidates','page_validation_requests','page_validation_targets'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)
            self.assertEqual(db.execute('SELECT applied_generation FROM contest_resources').fetchone()[0],0)


    def test_public_cpu_handoff_preserves_private_profile_and_upload_references(self):
        with self.repo.connection() as db:
            db.execute("INSERT INTO users(id,username,password_hash,profile_text) VALUES (999999,'private-fixture','fixture','private profile')")
            db.execute("INSERT INTO documents(id,user_id,title,path,pages) VALUES ('private-upload',999999,'private','private-fixture.pdf','[]')")
            user=dict(db.execute('SELECT * FROM users WHERE id=999999').fetchone())
            document=dict(db.execute("SELECT * FROM documents WHERE id='private-upload'").fetchone())
        self.downloaded()
        reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'],lease_seconds=180))
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        with self.repo.connection() as db:
            self.assertEqual(dict(db.execute('SELECT * FROM users WHERE id=999999').fetchone()),user)
            self.assertEqual(dict(db.execute("SELECT * FROM documents WHERE id='private-upload'").fetchone()),document)



@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class PublicCpuIngressPostgresTest(PublicCpuIngressTest):
    repository=contracts.IngestionPostgresTest.repository

    def validator(self,job):
        import psycopg,uuid,subprocess,sys
        from psycopg.conninfo import make_conninfo,conninfo_to_dict
        from psycopg import sql
        owner=self.repo.database_url
        application='app_'+uuid.uuid4().hex
        validator='validator_'+uuid.uuid4().hex
        with psycopg.connect(owner,autocommit=True) as db:
            for login in (application,validator):
                db.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'fixture' NOSUPERUSER NOCREATEDB NOCREATEROLE").format(sql.Identifier(login)))
        subprocess.run([sys.executable,'deploy/maintenance/provision_page_validation.py','--application-login',application,
            '--validator-login',validator,'--schema',conninfo_to_dict(owner)['options'].split('=')[1]],
            env={**os.environ,'DATABASE_URL':owner},capture_output=True,text=True,timeout=20,check=True)
        self.repo.database_url=make_conninfo(owner,user=validator,password='fixture')
        try:
            return run_page_validation(self.repo,job)
        finally:
            self.repo.database_url=owner

    def test_shared_document_reader_yields_instead_of_deadlocking_checkpoint(self):
        import time
        from app.page_validation_readers import lock_document_validation
        from app.worker import process_job
        association=self.downloaded()
        job=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
        with self.repo.connection() as db:
            digest=db.execute('SELECT digest FROM resource_versions WHERE resource_key=?',(association['resource_key'],)).fetchone()[0]
            lock_document_validation(db,digest)
            started=time.monotonic()
            self.assertEqual(process_job(self.repo,self.queue,job,'/unused/catalog.json'),'deferred')
            self.assertLess(time.monotonic()-started,5)
        with self.repo.connection() as db:
            row=db.execute('SELECT state,attempts FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()
            self.assertEqual((row['state'],row['attempts']),('queued',0))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0],0)



class GazetteCpuIngressTest(unittest.TestCase):
    setUpBase=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository
    from test_ingestion_gazette import GazetteAssertions
    prepare=GazetteAssertions.prepare

    def setUp(self):
        self.setUpBase()
        env=patch.dict(os.environ,{'DENTRO_PAGE_VALIDATION_MODE':'current'})
        env.start()
        self.addCleanup(env.stop)

    def test_gazette_native_checkpoint_queues_validator_and_cannot_publish_old_boolean(self):
        from app.ingestion_gazette_cpu import index_edition_cpu
        from app.ingestion_gazette import schedule_edition
        self.prepare([['An official publication contains sufficient readable native text and salary 5000.']])
        schedule_edition(self.repo,self.index)
        job=self.queue.claim(['ingestion_gazette'],lease_seconds=180)
        index_edition_cpu(self.repo,job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT accepted FROM gazette_index_pages').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_acts').fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind IN ('ingestion_layout','ingestion_ocr','ingestion_gazette_vision')").fetchone()[0],0)

    def test_selected_vision_is_pinned_without_cpu_reauthorization(self):
        from app.page_validation_store import retain_candidate,retain_decision
        from app.page_validation_ingress import prepare_cpu_validation,require_cpu_policy
        from app.ingestion_page_cache import obtain_native_batch
        from app.ingestion_gazette_validation import pin_gazette_batch
        from app.ingestion_routes import RouteChanged
        self.prepare([['Official publication with sufficient readable content and salary 5000.']])
        with self.repo.connection() as db:
            index=dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?',(self.index,)).fetchone())
            edition=json.loads(index['payload'])
            digest=edition['document']['sha256']
            policy=require_cpu_policy(db,digest,prepare_cpu_validation())
            candidate=retain_candidate(db,digest,1,'vision',{'page':1,'text':'Official salary 5000.'},'test','a'*64)
            decision=retain_decision(db,candidate,policy,[],'accepted','fixture',{})
            db.execute('INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)',(digest,1,policy,1,candidate,decision))
        batch=obtain_native_batch(self.repo,edition['document'],1,1,30)
        with self.repo.connection() as db:
            self.assertEqual(pin_gazette_batch(db,index,edition,batch),{1})
            batch['pages'][0]['text']='Forged salary 9999.'
            with self.assertRaises(RouteChanged):pin_gazette_batch(db,index,edition,batch)

    validator=PublicCpuIngressTest.validator

    def test_rejected_native_advances_through_layout_and_ocr_validation(self):
        from app.ingestion_gazette_cpu import index_edition_cpu
        from app.ingestion_gazette import schedule_edition
        from app.ingestion_gazette_repair import schedule_page_repair
        from test_ingestion_gazette_repair import GazetteRepairAssertions
        lines=['Cargo   Vagas   Salario','Analista   2   5000','Texto (cid:123) com falha na codificacao da fonte original.',
               'Concurso publico com remuneracao para tecnologia da informacao e requisitos do cargo.']
        self.prepare([lines])
        schedule_edition(self.repo,self.index)
        index_edition_cpu(self.repo,self.queue.claim(['ingestion_gazette'],lease_seconds=180))
        self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180))
        for stage,text in (('layout','x'),('ocr',' '.join(lines))):
            with self.repo.connection() as db:
                index=dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?',(self.index,)).fetchone())
                schedule_page_repair(db,self.repo,index,json.loads(index['payload']))
            job=self.queue.claim(['ingestion_'+stage],lease_seconds=180)
            self.assertIsNotNone(job,stage)
            self.assertEqual(GazetteRepairAssertions.process_page(self,job,text,95).outcome,'waiting_page_validation')
            validation=self.queue.claim(['ingestion_validation'],lease_seconds=180)
            self.assertIsNotNone(validation)
            self.assertEqual(self.validator(validation).outcome,'succeeded')
        with self.repo.connection() as db:
            stages={r['stage'] for r in db.execute('SELECT c.stage FROM page_validation_decisions d JOIN page_validation_candidates c ON c.id=d.candidate_id')}
            self.assertEqual(stages,{'native','layout','ocr'})



@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class GazetteCpuIngressPostgresTest(GazetteCpuIngressTest):
    repository=contracts.IngestionPostgresTest.repository
    validator=PublicCpuIngressPostgresTest.validator


class LinkedCpuIngressTest(unittest.TestCase):
    postgres=False
    validator=PublicCpuIngressTest.validator

    def test_legacy_cached_linked_pages_cannot_grant_ownership_before_validation(self):
        from test_ingestion_linked_act_preview import LinkedActPreviewTest,LinkedActPreviewPostgresTest
        from app.worker import process_job
        from app.ingestion_page_plan import retain_page_batch
        fixture_type=LinkedActPreviewPostgresTest if self.postgres else LinkedActPreviewTest
        fixture=fixture_type('test_repeated_observation_does_not_duplicate_preview')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.repo,self.queue=fixture.repo,fixture.queue
        fixture.admitted()
        body=edition_pdf([['Documento oficial complementar com informacoes sobre concurso publico e remuneracao de 5000 reais.']])
        fetch=self.queue.claim(['ingestion_inspection'])
        with patch('app.ingestion_linked_act_preview.fetch',return_value=body):
            self.assertEqual(process_job(self.repo,self.queue,fetch,fixture.snapshot),'linked_act_fetched')
        native=self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo,self.queue,native,fixture.snapshot),'linked_act_awaiting_layout')
        with self.repo.connection() as db:
            payload=json.loads(db.execute('SELECT payload FROM worker_jobs WHERE id=?',(native['id'],)).fetchone()[0])
            digest=payload['linked_act']['document']['sha256']
            row=db.execute("SELECT payload FROM document_page_versions WHERE digest=? AND stage='native'",(digest,)).fetchone()
            page={**json.loads(row['payload']),'extraction_method':'docling','validation':{'accepted':True}}
            retain_page_batch(db,digest,'layout',{'total_pages':1,'pages':[page]})
        with patch.dict(os.environ,{'DENTRO_PAGE_VALIDATION_MODE':'current'}):
            for _ in range(2):
                with self.repo.connection() as db:
                    db.execute("UPDATE worker_jobs SET available_at=0 WHERE kind='ingestion_layout' AND state='queued'")
                layout=self.queue.claim(['ingestion_layout'],lease_seconds=180)
                self.assertIsNotNone(layout)
                with patch('app.ingestion_linked_act_layout.run_controlled_process',side_effect=AssertionError('must adopt cache')):
                    self.assertEqual(process_job(self.repo,self.queue,layout,fixture.snapshot),'waiting_page_validation')
                with self.repo.connection() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_resource_grants WHERE method='isolated_act' AND active=1").fetchone()[0],0)
                self.assertEqual(self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180)).outcome,'succeeded')
        with self.repo.connection() as db:
            stages={row['stage'] for row in db.execute('SELECT c.stage FROM page_validation_decisions d JOIN page_validation_candidates c ON c.id=d.candidate_id WHERE c.document_sha256=?',(digest,))}
            self.assertEqual(stages,{'native','layout'})

    def test_opening_preview_authorizes_validation_without_a_circular_grant(self):
        from test_ingestion_linked_act_preview import LinkedActPreviewTest,LinkedActPreviewPostgresTest
        from app.ingestion_permissions import require_resource_permission
        fixture_type=LinkedActPreviewPostgresTest if self.postgres else LinkedActPreviewTest
        fixture=fixture_type('test_repeated_observation_does_not_duplicate_preview')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.repo,self.queue=fixture.repo,fixture.queue
        fixture.admitted()
        with patch.dict(os.environ,{'DENTRO_PAGE_VALIDATION_MODE':'current'}):
            parent=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
            self.assertIsNotNone(parent)
            self.assertEqual(reconcile_pdf(self.repo,parent).outcome,'waiting')
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],2)
                association=dict(db.execute('SELECT * FROM contest_resources WHERE id=?',(parent['payload']['association_id'],)).fetchone())
                self.assertEqual(association['reason'],'waiting_page_validation')
            for _ in range(2):
                self.assertEqual(self.validator(self.queue.claim(['ingestion_validation'],lease_seconds=180)).outcome,'succeeded')
            with self.repo.connection() as db:
                require_resource_permission(db,json.loads(association['desired_input']))
            repair_association_jobs(self.repo,source_ids={parent['payload']['source_id']})
            resumed=self.queue.claim(['ingestion_reconcile'],lease_seconds=180)
            self.assertIsNotNone(resumed)
            self.assertEqual(resumed['payload']['association_id'],parent['payload']['association_id'])



@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class LinkedCpuIngressPostgresTest(LinkedCpuIngressTest):
    postgres=True
    validator=PublicCpuIngressPostgresTest.validator
