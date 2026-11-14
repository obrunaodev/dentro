from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import tempfile
from pathlib import Path
import unittest

from app.ingestion_routes import capture_routes, set_route
from app.job_queue import JobQueue, LeaseLost
from app.page_validation_jobs import enqueue_validation, commit_validation
from app.page_validation_store import retain_candidate, retain_policy


class ValidationCommitTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.repo = self.repository(str(Path(self.folder.name) / 'test.sqlite'))
        for route in ('shared-resources', 'source:test'):
            set_route(self.repo, route, 'v2', 0, {'reason': 'test'})
        with self.repo.connection() as db:
            native = retain_candidate(db, 'a'*64, 1, 'native', {'page':1,'text':'test'}, 'test', 'b'*64)
            candidate = retain_candidate(db, 'a'*64, 1, 'vision', {'page':1,'text':'test','model':'test','uncertain':False}, 'test', 'b'*64)
            db.execute("INSERT INTO discovery_records VALUES ('test','record',1,'publication','{}','pending','{}',NULL,0)")
            policy = retain_policy(db, 'test', 'c'*64, 'test')
            fence = capture_routes(db, ['shared-resources','source:test'], 'v2')
        key = enqueue_validation(self.repo, candidate, policy, {'selection_generation':0, 'native_candidate_id':native, 'document':{'sha256':'a'*64,'archive_key':'fixture/'+'a'*64,'media_type':'application/pdf'}, 'record_key':'record','record_revision':1}, fence, 'test')
        self.job = JobQueue(self.repo).claim(['ingestion_validation'])
        with self.repo.connection() as db:
            self.expected = dict(db.execute('SELECT * FROM page_validation_requests WHERE id=?',(key,)).fetchone())
        self.proposal = {'outcome':'accepted','reason':'test'}
        self.dependencies=[{'role':'native','ordinal':0,'kind':'candidate','id':native}]

    def repository(self, path):
        return LocalRepository(path)

    def test_atomic_commit_and_expired_duplicate(self):
        commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT state FROM worker_jobs').fetchone()[0],'succeeded')
        with self.assertRaises(LeaseLost):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)

    def test_changed_request_commits_nothing(self):
        with self.repo.connection() as db:
            db.execute('UPDATE page_validation_requests SET generation=generation+1')
        with self.assertRaisesRegex(ValueError,'inputs advanced'):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],0)

    def test_source_change_prevents_commit(self):
        with self.repo.connection() as db:
            db.execute("UPDATE discovery_records SET revision=2 WHERE source_id='test'")
        with self.assertRaisesRegex(ValueError, 'source evidence changed'):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)

    def test_policy_tampering_prevents_commit(self):
        with self.repo.connection() as db:
            db.execute("UPDATE page_validation_policies SET payload='{}'")
        with self.assertRaisesRegex(ValueError, 'Policy content changed'):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)

    def test_duplicate_requests_coalesce(self):
        envelope = json.loads(self.expected['snapshot'])
        payload = self.job['payload']
        key = enqueue_validation(self.repo,self.expected['candidate_id'], self.expected['policy_id'],
            envelope['input'],payload['_ingestion_fence'],payload['source_id'])
        self.assertEqual(key,self.expected['id'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0],1)

    def test_source_pause_prevents_commit(self):
        from app.ingestion_routes import RouteChanged
        set_route(self.repo,'source:test','paused',1,{'reason':'test'})
        with self.assertRaises(RouteChanged):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)

    def test_superseded_policy_request_cannot_select(self):
        with self.repo.connection() as db:
            policy=retain_policy(db,'replacement','d'*64,'test')
        envelope=json.loads(self.expected['snapshot'])
        enqueue_validation(self.repo,self.expected['candidate_id'],policy,envelope['input'],
            self.job['payload']['_ingestion_fence'],'test')
        with self.assertRaisesRegex(ValueError,'superseded'):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)

    def test_lost_lease_commits_nothing(self):
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0')
        with self.assertRaises(LeaseLost):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],0)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ValidationPostgresCommitTest(ValidationCommitTest):
    def repository(self, path):
        from test_ingestion_contracts import IngestionPostgresTest
        return IngestionPostgresTest.repository(self, path)

    def setUp(self):
        super().setUp()
        import psycopg
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        self.owner_url = self.repo.database_url
        import uuid
        from psycopg import sql
        app_login='app_'+uuid.uuid4().hex
        validator_login='validator_'+uuid.uuid4().hex
        with psycopg.connect(self.owner_url, autocommit=True) as db:
            for login in (app_login,validator_login):
                db.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'fixture' NOSUPERUSER NOCREATEDB NOCREATEROLE").format(sql.Identifier(login)))
        import subprocess,sys
        result=subprocess.run([sys.executable,'deploy/maintenance/provision_page_validation.py',
            '--application-login',app_login,'--validator-login',validator_login,
            '--schema',conninfo_to_dict(self.owner_url)['options'].split('=')[1]],
            env={**os.environ,'DATABASE_URL':self.owner_url},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.application_url=make_conninfo(self.owner_url,user=app_login,password='fixture')
        self.repo.database_url=make_conninfo(self.owner_url,user=validator_login,password='fixture')

    def test_validator_cannot_overwrite_decision_history(self):
        import psycopg
        commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), self.repo.connection() as db:
            db.execute("UPDATE page_validation_decisions SET outcome='rejected'")

    def test_owner_is_refused_by_application_boundary(self):
        from app.page_validation_worker import require_validator
        import psycopg
        from app.postgres import Connection, row_factory
        with psycopg.connect(self.owner_url, row_factory=row_factory) as raw:
            with self.assertRaises(PermissionError):
                require_validator(Connection(raw))

    def test_application_role_cannot_insert_decision(self):
        import psycopg
        with psycopg.connect(self.application_url,autocommit=True) as db:
            for table in ('page_validation_decisions','page_validation_selections','page_validation_evidence','page_validation_outbox'):
                with self.subTest(table=table), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute('INSERT INTO '+table+' SELECT * FROM '+table)

    def test_application_cannot_rewrite_legacy_migration_history(self):
        import psycopg
        with psycopg.connect(self.application_url,autocommit=True) as db:
            for table in ('page_validation_legacy_pages','page_validation_job_migrations'):
                with self.subTest(table=table), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    db.execute('DELETE FROM '+table+' WHERE 1=0')

    def test_policy_tampering_prevents_commit(self):
        import psycopg
        with psycopg.connect(self.owner_url, autocommit=True) as db:
            db.execute("UPDATE page_validation_policies SET payload='{}'")
        with self.assertRaisesRegex(ValueError,'Policy content changed'):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)

    def prepare_worker_job(self, official=False, stage='vision', evidence=None):
        import hashlib
        from app.pdf_text import native_pdf_page
        from test_positional_url_evidence import sample_pdf
        import psycopg
        path=Path(self.folder.name)/'sample.pdf'
        if evidence is not None:
            path.write_bytes(Path(evidence['path']).read_bytes())
            retained=evidence['candidate']
            number=retained['page']
        elif official:
            path.write_bytes(Path(os.environ['DENTRO_OFFICIAL_PAGE65_PDF']).read_bytes())
            with open(os.environ['DENTRO_OFFICIAL_PAGE65_RESPONSE'],encoding='utf-8') as source:
                retained=json.load(source)['page']
            number=65
        else:
            sample_pdf(str(path))
            number=1
            retained=None
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        original=native_pdf_page(str(path),number)
        if retained is None:
            retained={'page':number,'text':original['text'],'model':'fixture','uncertain':False}
        elif stage=='vision':
            retained={name:retained[name] for name in ('page','text','model','uncertain')}
        else:
            retained={name:retained[name] for name in ('page','text','extraction_method','ocr_confidence') if name in retained}
        document={'sha256':digest,'archive_key':'fixture/'+digest,'media_type':'application/pdf'}
        archive=Path(self.folder.name)/'source-archive'/'fixture'
        archive.mkdir(parents=True)
        (archive/digest).write_bytes(path.read_bytes())
        from app.page_validation_policy import runtime_policy_fields
        policy_fields=runtime_policy_fields()
        with psycopg.connect(self.owner_url, autocommit=True) as raw:
            from app.postgres import Connection, row_factory
            raw.row_factory=row_factory
            db=Connection(raw)
            native=retain_candidate(db,digest,number,'native',original,'fixture','b'*64)
            candidate=retain_candidate(db,digest,number,stage,retained,'fixture','b'*64)
            policy=retain_policy(db,*policy_fields)
            fence=capture_routes(db,['shared-resources','source:test'],'v2')
        old=self.repo.database_url
        self.repo.database_url=self.application_url
        try:
            key=enqueue_validation(self.repo,candidate,policy,{'selection_generation':0,'native_candidate_id':native,
                'document':document,'record_key':'record','record_revision':1},fence,'test')
        finally:
            self.repo.database_url=old
        job=JobQueue(self.repo).claim(['ingestion_validation'],lease_seconds=150)
        self.assertEqual(job['payload']['request_id'],key)
        return job

    @unittest.skipUnless(os.environ.get('DENTRO_OFFICIAL_PAGE22_PDF') and os.environ.get('DENTRO_OFFICIAL_PAGE22_REQUEST'),
                         'Private original page 22 inputs not supplied')
    def test_original_page22_ocr_commits_via_restricted_validator(self):
        import hashlib
        from unittest.mock import patch
        from app.page_validation_worker import run_page_validation
        from app.page_validation_store import resolve_page
        request=json.loads(Path(os.environ['DENTRO_OFFICIAL_PAGE22_REQUEST']).read_text())
        job=self.prepare_worker_job(stage='ocr',evidence={'path':os.environ['DENTRO_OFFICIAL_PAGE22_PDF'],
                                                       'candidate':request['candidate']})
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}):
            self.assertEqual(run_page_validation(self.repo,job).outcome,'succeeded')
        with self.repo.connection() as db:
            policy=db.execute('SELECT policy_id FROM page_validation_requests WHERE id=?',(job['payload']['request_id'],)).fetchone()[0]
            decision=resolve_page(db,request['digest'],22,policy)
            self.assertEqual(decision['state'],'accepted')
            self.assertEqual(decision['candidate']['text'],request['candidate']['text'])
            self.assertEqual(hashlib.sha256(decision['candidate']['text'].encode()).hexdigest(),
                             'da98770a9fa01601b4a1bffe13609e2189b81c9645d456ec77a86b8f02f20b8d')
            self.assertEqual(db.execute('SELECT reason FROM page_validation_decisions WHERE id=?',(decision['decision_id'],)).fetchone()[0],
                             'automatic_quality_checks_passed')

    def test_real_supervised_worker_commits(self):
        from unittest.mock import patch
        from app.worker import execute_job
        job=self.prepare_worker_job()
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}):
            result=execute_job(self.repo,job,str(Path(self.folder.name)/'catalog.json'))
        self.assertEqual(result.outcome,'succeeded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM processing_turns WHERE state='finished'").fetchone()[0],1)

    @unittest.skipUnless(os.environ.get('DENTRO_OFFICIAL_PAGE65_PDF') and os.environ.get('DENTRO_OFFICIAL_PAGE65_RESPONSE'),
                         'Private official evidence not supplied')
    def test_official_pdf_through_registered_worker(self):
        from unittest.mock import patch
        from app.worker import execute_job
        job=self.prepare_worker_job(official=True)
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}):
            result=execute_job(self.repo,job,str(Path(self.folder.name)/'catalog.json'))
        self.assertEqual(result.outcome,'succeeded')
        with self.repo.connection() as db:
            decision=db.execute('SELECT outcome,reason FROM page_validation_decisions').fetchone()
            self.assertEqual(tuple(decision.values()),('accepted','url_continuation_verified'))

    def test_source_change_prevents_commit(self):
        import psycopg
        with psycopg.connect(self.owner_url,autocommit=True) as db:
            db.execute("UPDATE discovery_records SET revision=2 WHERE source_id='test'")
        with self.assertRaisesRegex(ValueError,'source evidence changed'):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)

    def test_duplicate_requests_coalesce(self):
        old=self.repo.database_url
        self.repo.database_url=self.application_url
        try:
            super().test_duplicate_requests_coalesce()
        finally:
            self.repo.database_url=old

    def test_competing_sources_cannot_overwrite_selection(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        import psycopg
        from app.postgres import Connection,row_factory
        with psycopg.connect(self.owner_url,autocommit=True,row_factory=row_factory) as raw:
            db=Connection(raw)
            # A second producer has its own source ownership but shares page storage.
            raw.execute("INSERT INTO discovery_records VALUES ('peer','record',1,'publication','{}','pending','{}',NULL,0)")
        old=self.repo.database_url
        self.repo.database_url=self.owner_url
        try:
            set_route(self.repo,'source:peer','v2',0,{'reason':'test'})
            with self.repo.connection() as db:
                fence=capture_routes(db,['shared-resources','source:peer'],'v2')
            key=enqueue_validation(self.repo,self.expected['candidate_id'],self.expected['policy_id'],
                json.loads(self.expected['snapshot'])['input'],fence,'peer')
        finally:
            self.repo.database_url=old
        other=JobQueue(self.repo).claim(['ingestion_validation'])
        with self.repo.connection() as db:
            expected=dict(db.execute('SELECT * FROM page_validation_requests WHERE id=?',(key,)).fetchone())
        barrier=Barrier(2)
        def commit(pair):
            barrier.wait(timeout=10)
            try:
                commit_validation(self.repo,pair[0],pair[1],self.proposal,self.dependencies)
                return 'committed'
            except ValueError as error:
                return str(error)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(commit,[(self.job,self.expected),(other,expected)]))
        self.assertEqual(results.count('committed'),1)
        self.assertIn('Validation selection advanced',results)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],1)

    def test_failure_during_ack_rolls_back_all_records(self):
        import psycopg
        with psycopg.connect(self.owner_url,autocommit=True) as db:
            db.execute("""CREATE FUNCTION fail_ack() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN IF NEW.state='succeeded' THEN RAISE EXCEPTION 'simulated commit failure'; END IF;
                RETURN NEW; END $$""")
            db.execute('CREATE TRIGGER reject_ack BEFORE UPDATE ON worker_jobs FOR EACH ROW EXECUTE FUNCTION fail_ack()')
        with self.assertRaisesRegex(psycopg.Error,'simulated commit failure'):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)
        with self.repo.connection() as db:
            for table in ('page_validation_decisions','page_validation_evidence','page_validation_selections','page_validation_outbox'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)
            self.assertEqual(db.execute('SELECT state FROM worker_jobs').fetchone()[0],'running')

    def test_source_pause_prevents_commit(self):
        old=self.repo.database_url
        self.repo.database_url=self.owner_url
        try:
            set_route(self.repo,'source:test','paused',1,{'reason':'test'})
        finally:
            self.repo.database_url=old
        from app.ingestion_routes import RouteChanged
        with self.assertRaises(RouteChanged):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)

    def test_superseded_policy_request_cannot_select(self):
        old=self.repo.database_url
        self.repo.database_url=self.application_url
        try:
            with self.repo.connection() as db:
                policy=retain_policy(db,'replacement','d'*64,'test')
            enqueue_validation(self.repo,self.expected['candidate_id'],policy,json.loads(self.expected['snapshot'])['input'],
                self.job['payload']['_ingestion_fence'],'test')
        finally:
            self.repo.database_url=old
        with self.assertRaisesRegex(ValueError,'superseded'):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)

    def test_unavailable_ocr_waits_without_consuming_budget(self):
        from unittest.mock import patch
        from app.ingestion_controlled_process import run_controlled_process
        from app.worker import execute_job
        import sys
        job=self.prepare_worker_job()
        def process(repo,claimed,turn,command):
            return run_controlled_process(repo,claimed,turn,[sys.executable,'-c',
                'print(' + repr(json.dumps({'outcome':'unresolved','reason':'independent_ocr_not_verified'})) + ',flush=True)'])
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}), \
                patch('app.page_validation_worker.run_controlled_process',side_effect=process):
            result=execute_job(self.repo,job,str(Path(self.folder.name)/'catalog.json'))
        self.assertEqual(result.outcome,'waiting_dependency')
        with self.repo.connection() as db:
            row=db.execute('SELECT state,attempts FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()
            self.assertEqual(tuple(row.values()),('queued',0))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)

    def test_malformed_output_spends_bounded_retry(self):
        from unittest.mock import patch
        from app.ingestion_controlled_process import run_controlled_process
        from app.worker import process_job
        import sys
        job=self.prepare_worker_job()
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET max_attempts=1 WHERE id=?',(job['id'],))
        job['max_attempts']=1
        def process(repo,claimed,turn,command):
            return run_controlled_process(repo,claimed,turn,[sys.executable,'-c','print("malformed",flush=True)'])
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}), \
                patch('app.page_validation_worker.run_controlled_process',side_effect=process):
            result=process_job(self.repo,JobQueue(self.repo),job,str(Path(self.folder.name)/'catalog.json'))
        self.assertEqual(result,'retry')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()[0],'dead')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)

    def test_source_changes_while_worker_computes(self):
        from unittest.mock import patch
        from app.ingestion_controlled_process import run_controlled_process
        from app.worker import process_job
        import psycopg
        job=self.prepare_worker_job()
        def process(repo,claimed,turn,command):
            result=run_controlled_process(repo,claimed,turn,command)
            with psycopg.connect(self.owner_url,autocommit=True) as db:
                db.execute("UPDATE discovery_records SET revision=2 WHERE source_id='test'")
            return result
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}), \
                patch('app.page_validation_worker.run_controlled_process',side_effect=process):
            self.assertEqual(process_job(self.repo,JobQueue(self.repo),job,str(Path(self.folder.name)/'catalog.json')),'retry')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],0)

    def test_unconfirmed_launch_keeps_physical_slot(self):
        from unittest.mock import patch
        from app.worker import execute_job
        from app.pdf_text import ExtractionError
        job=self.prepare_worker_job()
        def process(repo,claimed,turn,command):
            with repo.connection() as db:
                db.execute("UPDATE processing_turns SET state='stopping',process_receipt=? WHERE id=?",
                    (json.dumps({'confirmed_exit':False,'process_started':True}),turn['id']))
            raise ExtractionError('Unconfirmed child exit')
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}), \
                patch('app.page_validation_worker.run_controlled_process',side_effect=process), \
                self.assertRaises(ExtractionError):
            execute_job(self.repo,job,str(Path(self.folder.name)/'catalog.json'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM processing_turns').fetchone()[0],'stopping')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)

    def test_application_cannot_commit_a_supplied_proposal(self):
        old=self.repo.database_url
        self.repo.database_url=self.application_url
        try:
            with self.assertRaises(PermissionError):
                commit_validation(self.repo,self.job,self.expected,{'outcome':'accepted','reason':'forged'},self.dependencies)
        finally:
            self.repo.database_url=old

    def test_candidate_tampering_cannot_publish(self):
        import psycopg
        with psycopg.connect(self.owner_url,autocommit=True) as db:
            db.execute("UPDATE page_validation_candidates SET payload=%s WHERE id=%s",
                       (json.dumps({"page":1,"text":"changed"}),self.expected['candidate_id']))
        with self.assertRaisesRegex(ValueError,'Candidate content changed'):
            commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)

    def test_completed_request_is_not_automatically_restarted(self):
        commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)
        old=self.repo.database_url
        self.repo.database_url=self.application_url
        try:
            envelope=json.loads(self.expected['snapshot'])
            enqueue_validation(self.repo,self.expected['candidate_id'],self.expected['policy_id'],envelope['input'],
                self.job['payload']['_ingestion_fence'],'test')
        finally:
            self.repo.database_url=old
        with self.repo.connection() as db:
            row=db.execute('SELECT state,attempts FROM worker_jobs WHERE id=?',(self.job['id'],)).fetchone()
            self.assertEqual(tuple(row.values()),('succeeded',1))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],1)

    def test_policy_superseded_while_worker_computes(self):
        from unittest.mock import patch
        from app.ingestion_controlled_process import run_controlled_process
        from app.worker import process_job
        from app.postgres import PostgresRepository
        job=self.prepare_worker_job()
        producer=PostgresRepository(self.application_url)
        with producer.connection() as db:
            request=dict(db.execute('SELECT * FROM page_validation_requests WHERE id=?',(job['payload']['request_id'],)).fetchone())
            replacement=retain_policy(db,'replacement','d'*64,'test')
        def process(repo,claimed,turn,command):
            result=run_controlled_process(repo,claimed,turn,command)
            enqueue_validation(producer,request['candidate_id'],replacement,json.loads(request['snapshot'])['input'],
                claimed['payload']['_ingestion_fence'],'test')
            return result
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}), \
                patch('app.page_validation_worker.run_controlled_process',side_effect=process):
            self.assertEqual(process_job(self.repo,JobQueue(self.repo),job,str(Path(self.folder.name)/'catalog.json')),'retry')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)

    def test_native_candidate_uses_fast_worker_path(self):
        from unittest.mock import patch
        from app.worker import execute_job
        job=self.prepare_worker_job(stage='native')
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}):
            self.assertEqual(execute_job(self.repo,job,str(Path(self.folder.name)/'catalog.json')).outcome,'succeeded')
        with self.repo.connection() as db:
            result=json.loads(db.execute('SELECT result FROM page_validation_decisions').fetchone()[0])
            self.assertIn('native_verification',result)
            self.assertNotIn('independent_ocr',result)

    def test_layout_candidate_uses_independent_cpu_verification(self):
        from unittest.mock import patch
        from app.worker import execute_job
        job=self.prepare_worker_job(stage='layout')
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}):
            self.assertEqual(execute_job(self.repo,job,str(Path(self.folder.name)/'catalog.json')).outcome,'succeeded')

    def test_ocr_candidate_uses_independent_cpu_verification(self):
        from unittest.mock import patch
        from app.worker import execute_job
        job=self.prepare_worker_job(stage='ocr')
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}):
            self.assertEqual(execute_job(self.repo,job,str(Path(self.folder.name)/'catalog.json')).outcome,'succeeded')
