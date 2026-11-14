"""Exercise bounded legacy retention and atomic old-policy queue handoffs."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import tempfile
import unittest
from pathlib import Path

from app.page_validation_migration import migrate_legacy_pages, migrate_validation_jobs
from app.page_validation_store import retain_policy
from app.page_validation_jobs import enqueue_validation
from app.job_queue import JobQueue
import test_page_validation_jobs as jobs


class LegacyPagesTest(unittest.TestCase):
    def repository(self,path):
        return LocalRepository(path)

    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.repo=self.repository(str(Path(self.folder.name)/'development.sqlite3'))
        with self.repo.connection() as db:
            for page in range(1,4):
                db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                    ('a'*64,page,'native',1,json.dumps({'page':page,'text':'retained'}),
                     json.dumps({'accepted':page!=2}),0))

    def test_dry_run_restart_and_repeat_preserve_legacy_without_promoting(self):
        report=migrate_legacy_pages(self.repo,limit=1)
        self.assertEqual(report['pages'][0]['reason'],'legacy_requires_revalidation')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_legacy_pages').fetchone()[0],0)
        migrate_legacy_pages(self.repo,limit=1,apply=True)
        migrate_legacy_pages(self.repo,limit=2,apply=True)
        self.assertEqual(migrate_legacy_pages(self.repo,apply=True)['pages'],[])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0],3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_legacy_pages').fetchone()[0],3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requirements').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT reason FROM page_validation_legacy_pages WHERE page=2').fetchone()[0],'legacy_rejected')

    def test_invalid_cache_is_retained_with_reason(self):
        with self.repo.connection() as db:
            db.execute("UPDATE document_page_versions SET payload='not json' WHERE page=1")
        report=migrate_legacy_pages(self.repo,apply=True)
        self.assertEqual(report['pages'][0]['reason'],'legacy_invalid_json')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT payload FROM page_validation_legacy_pages WHERE page=1').fetchone()[0],'not json')

    def test_bounds_are_enforced(self):
        for limit in (0,129,True):
            with self.assertRaises(ValueError):
                migrate_legacy_pages(self.repo,limit=limit)

    def test_second_pass_preserves_changed_bytes_as_separate_history(self):
        migrate_legacy_pages(self.repo,apply=True)
        with self.repo.connection() as db:
            db.execute('UPDATE document_page_versions SET validation=? WHERE page=1',(json.dumps({'accepted':False}),))
            db.execute("DELETE FROM ingestion_repair_cursors WHERE kind='validation_legacy_pages'")
        migrate_legacy_pages(self.repo,apply=True)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_legacy_pages WHERE page=1').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)


    def test_account_and_private_upload_references_are_unchanged(self):
        with self.repo.connection() as db:
            db.execute("INSERT INTO users(id,username,password_hash) VALUES (12345,'private-fixture','fixture')")
            db.execute("INSERT INTO documents(id,user_id,title,path) VALUES ('upload',12345,'private','private.pdf')")
            user=dict(db.execute('SELECT * FROM users WHERE id=12345').fetchone())
            document=dict(db.execute("SELECT * FROM documents WHERE id='upload'").fetchone())
        migrate_legacy_pages(self.repo,apply=True)
        with self.repo.connection() as db:
            self.assertEqual(dict(db.execute('SELECT * FROM users WHERE id=12345').fetchone()),user)
            self.assertEqual(dict(db.execute("SELECT * FROM documents WHERE id='upload'").fetchone()),document)


    def test_cli_defaults_to_dry_run_and_applies_only_explicitly(self):
        import subprocess
        import sys
        env={**os.environ,'DATA_DIR':self.folder.name}
        if hasattr(self.repo,'database_url'):
            env['DATABASE_URL']=self.repo.database_url
        else:
            env.pop('DATABASE_URL',None)
        command=[sys.executable,'-m','app.page_validation_migrate','pages','--limit','1']
        dry=subprocess.run(command,env=env,capture_output=True,text=True,timeout=20,check=True)
        self.assertFalse(json.loads(dry.stdout)['applied'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_legacy_pages').fetchone()[0],0)
        subprocess.run([*command,'--apply'],env=env,capture_output=True,text=True,timeout=20,check=True)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_legacy_pages').fetchone()[0],1)



class LegacyJobsTest(unittest.TestCase):
    setUp=jobs.ValidationCommitTest.setUp
    repository=jobs.ValidationCommitTest.repository

    def prepare_migration(self,state='queued',attempts=2):
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET state=?,attempts=?,lease_token=NULL,lease_until=NULL', (state,attempts))
            return retain_policy(db,'replacement','d'*64,'test')

    def test_budget_and_history_survive_atomic_replacement(self):
        policy=self.prepare_migration()
        self.assertEqual(len(migrate_validation_jobs(self.repo,policy)['jobs']),1)
        result=migrate_validation_jobs(self.repo,policy,apply=True)
        self.assertEqual(len(result['jobs']),1)
        self.assertEqual(migrate_validation_jobs(self.repo,policy,apply=True)['jobs'],[])
        with self.repo.connection() as db:
            old=db.execute('SELECT * FROM worker_jobs WHERE id=?',(self.job['id'],)).fetchone()
            new=db.execute('SELECT * FROM worker_jobs WHERE id<>?',(self.job['id'],)).fetchone()
            self.assertEqual((old['state'],old['attempts']),('cancelled',2))
            self.assertEqual((new['state'],new['attempts'],new['max_attempts']),('queued',2,5))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)

    def test_exhausted_request_stays_dead(self):
        policy=self.prepare_migration('dead',5)
        migrate_validation_jobs(self.repo,policy,apply=True)
        with self.repo.connection() as db:
            row=db.execute('SELECT state,attempts FROM worker_jobs WHERE id<>?',(self.job['id'],)).fetchone()
            self.assertEqual((row['state'],row['attempts']),('dead',5))

    def test_running_lease_is_not_moved(self):
        with self.repo.connection() as db:
            policy=retain_policy(db,'replacement','d'*64,'test')
        self.assertEqual(migrate_validation_jobs(self.repo,policy,apply=True)['jobs'],[])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT lease_token FROM worker_jobs').fetchone()[0],self.job['lease_token'])

    def test_existing_replacement_budget_is_not_overwritten(self):
        policy=self.prepare_migration('dead',5)
        envelope=json.loads(self.expected['snapshot'])
        key=enqueue_validation(self.repo,self.expected['candidate_id'],policy,envelope['input'],
            self.job['payload']['_ingestion_fence'],'test')
        migrate_validation_jobs(self.repo,policy,apply=True)
        with self.repo.connection() as db:
            row=db.execute('SELECT state,attempts FROM worker_jobs WHERE job_key=?',('page-validation:'+key,)).fetchone()
            self.assertEqual((row['state'],row['attempts']),('queued',0))

    def test_paused_source_reports_blocker_without_cancelling_old_job(self):
        from app.ingestion_routes import set_route
        policy=self.prepare_migration()
        set_route(self.repo,'source:test','paused',1,{'reason':'fixture'})
        report=migrate_validation_jobs(self.repo,policy,apply=True)
        self.assertEqual(report['jobs'][0]['reason'],'migration_blocked')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT state FROM worker_jobs').fetchone()[0],'queued')

    def test_explicit_model_retry_is_unchanged(self):
        policy=self.prepare_migration()
        payload={**self.job['payload'],'explicit_vision_retry':True}
        queue=JobQueue(self.repo)
        queue.enqueue('ingestion_gazette_vision','explicit-vision',payload)
        before=queue.get('explicit-vision')
        migrate_validation_jobs(self.repo,policy,apply=True)
        self.assertEqual(queue.get('explicit-vision'),before)

    def test_dry_run_does_not_register_new_policy(self):
        self.prepare_migration()
        policy='f'*64
        report=migrate_validation_jobs(self.repo,policy)
        self.assertEqual(len(report['jobs']),1)
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM page_validation_policies WHERE id=?',(policy,)).fetchone())


    def test_repeated_policy_upgrades_do_not_reset_exhausted_budget(self):
        policy=self.prepare_migration('dead',5)
        migrate_validation_jobs(self.repo,policy,apply=True)
        with self.repo.connection() as db:
            newer=retain_policy(db,'newer','e'*64,'test')
        migrate_validation_jobs(self.repo,newer,apply=True)
        with self.repo.connection() as db:
            row=db.execute("SELECT j.state,j.attempts FROM worker_jobs j JOIN page_validation_requests r ON j.job_key='page-validation:' || r.id WHERE r.policy_id=?",(newer,)).fetchone()
            self.assertEqual((row['state'],row['attempts']),('dead',5))

    def test_cursor_allows_progress_past_a_blocked_job(self):
        from app.ingestion_routes import set_route
        policy=self.prepare_migration()
        set_route(self.repo,'source:test','paused',1,{'reason':'fixture'})
        report=migrate_validation_jobs(self.repo,policy,limit=1,apply=True)
        self.assertEqual(report['jobs'][0]['reason'],'migration_blocked')
        self.assertEqual(migrate_validation_jobs(self.repo,policy,after_job=report['next_cursor'])['jobs'],[])



@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class LegacyPagesPostgresTest(LegacyPagesTest):
    def repository(self,path):
        from test_ingestion_contracts import IngestionPostgresTest
        return IngestionPostgresTest.repository(self,path)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class LegacyJobsPostgresTest(LegacyJobsTest):
    def repository(self,path):
        from test_ingestion_contracts import IngestionPostgresTest
        return IngestionPostgresTest.repository(self,path)

    def test_busy_document_returns_a_bounded_blocker(self):
        import time
        from app.page_validation_readers import lock_document_validation
        policy=self.prepare_migration()
        with self.repo.connection() as db:
            lock_document_validation(db,'a'*64,exclusive=True)
            started=time.monotonic()
            result=migrate_validation_jobs(self.repo,policy,apply=True)
            self.assertLess(time.monotonic()-started,5)
            self.assertEqual(result['jobs'][0]['reason'],'migration_blocked')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0],1)



class CachedVerifierMigrationTest(unittest.TestCase):
    from test_ingestion_contracts import IngestionContractsTest
    from test_ingestion_gazette_repair import GazetteRepairAssertions
    setUp=IngestionContractsTest.setUp
    repository=IngestionContractsTest.repository
    prepare=GazetteRepairAssertions.prepare
    run_turn=GazetteRepairAssertions.run_turn
    process_page=GazetteRepairAssertions.process_page

    def test_cached_verifier_is_replaced_without_inference_or_promoting_old_claims(self):
        from app.ingestion_gazette_repair import schedule_vision_repair
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'],lease_seconds=150),'x')
        self.process_page(self.queue.claim(['ingestion_ocr'],lease_seconds=150),'x')
        with self.repo.connection() as db:
            index=dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?',(self.index,)).fetchone())
            edition=json.loads(index['payload'])
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_gazette_vision'")
            content={'page':1,'text':'Retained model text.','model':'fixture','uncertain':False,
                     'verification_version':VERIFICATION_VERSION-1,'independent_verification':True}
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'],1,'vision',edition['native_policy_version'],json.dumps(content),
                 json.dumps({'accepted':False,'reason':'vision_not_independently_verified'}),0))
            schedule_vision_repair(db,self.repo,index,edition)
            policy=retain_policy(db,'replacement','d'*64,'test')
        before=self.queue.summary()
        result=migrate_validation_jobs(self.repo,policy,apply=True)
        self.assertTrue(before)
        self.assertEqual(len(result['jobs']),1)
        self.assertEqual(result['jobs'][0]['reason'],'superseded_validation_policy',result)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)
            row=db.execute("SELECT payload FROM page_validation_candidates WHERE stage='vision'").fetchone()
            self.assertNotIn('independent_verification',json.loads(row['payload']))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_validation' AND state='queued'").fetchone()[0],1)
            saved=db.execute("SELECT payload FROM document_page_versions WHERE stage='vision'").fetchone()[0]
            self.assertTrue(json.loads(saved)['independent_verification'])
        self.assertEqual(migrate_validation_jobs(self.repo,policy,apply=True)['jobs'],[])
        # Another obsolete producer must not replace the already-current validation target.
        with self.repo.connection() as db:
            previous=db.execute("SELECT * FROM worker_jobs WHERE kind='ingestion_gazette_vision' AND job_key LIKE ?",('%:reverify:%',)).fetchone()
        payload=json.loads(previous['payload'])
        payload['cached_reverify']=VERIFICATION_VERSION-2
        key=previous['job_key'].rsplit(':',1)[0]+':'+str(VERIFICATION_VERSION-2)
        self.queue.enqueue('ingestion_gazette_vision',key,payload)
        repeated=migrate_validation_jobs(self.repo,policy,apply=True)
        self.assertEqual(repeated['jobs'][0]['reason'],'already_superseded_request')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_requests').fetchone()[0],1)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class CachedVerifierMigrationPostgresTest(CachedVerifierMigrationTest):
    def repository(self,path):
        from test_ingestion_contracts import IngestionPostgresTest
        return IngestionPostgresTest.repository(self,path)
