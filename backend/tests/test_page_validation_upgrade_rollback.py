"""Rollback selects retained evidence through a fresh fenced commit, not a database rewind."""
import json
import os
import unittest

import test_page_validation_jobs as jobs
import test_catalog_projection as catalog_tests
import test_catalog_projection_postgres as catalog_postgres
import test_page_validation_migration as migration_tests
import test_ingestion_contracts as contracts
from app.page_validation_jobs import enqueue_validation,commit_validation
from app.page_validation_store import retain_candidate
from app.job_queue import JobQueue


class SelectionRollbackTest(unittest.TestCase):
    def setUp(self):
        jobs.ValidationCommitTest.setUp(self)
        self.producer=self.repo
    repository=jobs.ValidationCommitTest.repository

    def next_request(self,candidate):
        with self.repo.connection() as db:
            generation=db.execute('SELECT generation FROM page_validation_selections').fetchone()[0]
        snapshot={**json.loads(self.expected['snapshot'])['input'],'selection_generation':generation}
        key=enqueue_validation(self.producer,candidate,self.expected['policy_id'],snapshot,self.job['payload']['_ingestion_fence'],'test')
        job=JobQueue(self.repo).claim(['ingestion_validation'])
        self.assertEqual(job['payload']['request_id'],key)
        with self.repo.connection() as db:
            expected=dict(db.execute('SELECT * FROM page_validation_requests WHERE id=?',(key,)).fetchone())
        return job,expected

    def changed_candidate(self):
        with self.producer.connection() as db:
            return retain_candidate(db,'a'*64,1,'vision',{'page':1,'text':'changed','model':'test','uncertain':False},'test','b'*64)

    def test_rollback_retains_later_writes_and_uses_a_new_revision(self):
        commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)
        owner=self.producer.create_user('rollback-later-writes','fixture')
        self.producer.set_profile(owner,'Written after the initial decision')
        with self.repo.connection() as db:
            initial=dict(db.execute('SELECT * FROM page_validation_selections').fetchone())
            first_revision=db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
        job,expected=self.next_request(self.changed_candidate())
        commit_validation(self.repo,job,expected,{'outcome':'rejected','reason':'changed candidate'},self.dependencies)
        job,expected=self.next_request(initial['candidate_id'])
        commit_validation(self.repo,job,expected,self.proposal,self.dependencies)
        with self.repo.connection() as db:
            restored=dict(db.execute('SELECT * FROM page_validation_selections').fetchone())
            self.assertEqual(restored['decision_id'],initial['decision_id'])
            self.assertEqual(restored['generation'],initial['generation']+2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],3)
            self.assertGreater(db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0],first_revision)
        self.assertEqual(self.repo.get_profile(owner),'Written after the initial decision')

    def test_stale_rollback_does_not_overwrite_a_newer_selection(self):
        commit_validation(self.repo,self.job,self.expected,self.proposal,self.dependencies)
        rollback,rollback_request=self.next_request(self.expected['candidate_id'])
        changed,changed_request=self.next_request(self.changed_candidate())
        commit_validation(self.repo,changed,changed_request,{'outcome':'rejected','reason':'later selection'},self.dependencies)
        with self.repo.connection() as db:
            before=dict(db.execute('SELECT * FROM page_validation_selections').fetchone())
            decisions=db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0]
        with self.assertRaisesRegex(ValueError,'selection advanced|superseded'):
            commit_validation(self.repo,rollback,rollback_request,self.proposal,self.dependencies)
        with self.repo.connection() as db:
            self.assertEqual(dict(db.execute('SELECT * FROM page_validation_selections').fetchone()),before)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],decisions)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class SelectionRollbackPostgresTest(SelectionRollbackTest):
    def setUp(self):
        fixture=jobs.ValidationPostgresCommitTest('test_atomic_commit_and_expired_duplicate')
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        for name in ('repo','job','expected','proposal','dependencies'):
            setattr(self,name,getattr(fixture,name))
        import copy
        self.producer=copy.copy(self.repo)
        self.producer.database_url=fixture.application_url

    def test_retained_archive_probe_uses_valid_bounded_postgres_sql(self):
        import tempfile
        from tools.validate_page_validation_upgrade import retained_document
        with tempfile.TemporaryDirectory() as output,self.assertRaisesRegex(ValueError,'No retained legacy PDF'):
            retained_document(self.repo,output)


class CopyGuardTest(unittest.TestCase):
    def test_unverified_or_external_targets_are_rejected_before_connecting(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from tools.validate_page_validation_upgrade import require_copy
        valid={'disposable_clone':True,'page_checksums_verified':True,'relation_integrity_verified':True,'system_identifier':'1'}
        cases=[({},valid),({'DENTRO_V12_ISOLATED_COPY':'1','PGHOST':'production'},valid),
               ({'DENTRO_V12_ISOLATED_COPY':'1','PGHOST':'dentro-v12-postgres'},{**valid,'page_checksums_verified':False}),
               ({'DENTRO_V12_ISOLATED_COPY':'1','PGHOST':'dentro-v12-postgres'},{**valid,'relation_integrity_verified':False}),
               ({'DENTRO_V12_ISOLATED_COPY':'1','PGHOST':'dentro-v12-postgres'},[])]
        with tempfile.TemporaryDirectory() as folder:
            marker=Path(folder)/'marker.json'
            for environment,value in cases:
                marker.write_text(json.dumps(value))
                with self.subTest(environment=environment),patch.dict(os.environ,environment,clear=True),patch('psycopg.connect') as connect:
                    with self.assertRaises(ValueError):require_copy(marker)
                    connect.assert_not_called()

    def test_missing_baseline_version_is_rejected_before_connecting(self):
        from unittest.mock import patch
        from tools.validate_page_validation_upgrade import schema_rehearsal
        with patch('psycopg.connect') as connect:
            for value in (None,True,0,-1,'36'):
                with self.subTest(value=value),self.assertRaisesRegex(ValueError,'explicit production baseline'):
                    schema_rehearsal('/unused',value)
            connect.assert_not_called()


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class BaselineSchemaPostgresTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from psycopg.conninfo import conninfo_to_dict
        from unittest.mock import patch
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.output=Path(self.folder.name)
        self.repo=contracts.IngestionPostgresTest.repository(self,str(self.output/'unused.sqlite'))
        names={'host':'PGHOST','port':'PGPORT','dbname':'PGDATABASE','user':'PGUSER','password':'PGPASSWORD','options':'PGOPTIONS'}
        settings=conninfo_to_dict(self.repo.database_url)
        environment=patch.dict(os.environ,{names[key]:value for key,value in settings.items() if key in names})
        environment.start();self.addCleanup(environment.stop)

    def test_wrong_baseline_is_rejected_without_changing_schema(self):
        from tools.validate_page_validation_upgrade import schema_rehearsal
        with self.repo.connection() as db:
            version=db.execute('SELECT MAX(version) FROM ingestion_schema_versions').fetchone()[0]
            before=db.execute('SELECT fingerprint FROM application_schema_state').fetchone()[0]
        with self.assertRaisesRegex(ValueError,f'Expected baseline schema {version+1}, found {version}'):
            schema_rehearsal(self.output,version+1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT fingerprint FROM application_schema_state').fetchone()[0],before)
        self.assertFalse((self.output/'baseline.json').exists())

    def test_both_complete_migration_passes_preserve_enrollment(self):
        from tools.validate_page_validation_upgrade import schema_rehearsal
        from app.page_validation_store import retain_policy
        with self.repo.connection() as db:
            version=db.execute('SELECT MAX(version) FROM ingestion_schema_versions').fetchone()[0]
            policy=retain_policy(db,'fixture','b'*64,'fixture')
            db.execute('INSERT INTO page_validation_requirements VALUES (?,?)',('a'*64,policy))
        result=schema_rehearsal(self.output,version)
        self.assertEqual((result['before_version'],result['after_version']),(version,version))
        self.assertEqual(len(result['migration_seconds']),2)
        with self.repo.connection() as db:
            db.execute('UPDATE page_validation_requirements SET document_sha256=?',('c'*64,))
            self.assertEqual({row[0] for row in db.execute('SELECT document_sha256 FROM page_validation_enrollments')},{'a'*64,'c'*64})

    def test_rehearsal_provisions_restricted_runtime_logins_in_actual_schema(self):
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        from tools.validate_page_validation_upgrade import provision_runtime_logins
        logins=provision_runtime_logins()
        self.assertEqual(len({conninfo_to_dict(value)['password'] for value in logins.values()}),2)
        identities=[]
        for key in ('application','validator'):
            with psycopg.connect(logins[key],autocommit=True) as db:
                identity,superuser,create_roles=db.execute('SELECT current_user,rolsuper,rolcreaterole FROM pg_roles WHERE rolname=current_user').fetchone()
                identities.append(identity)
                self.assertFalse(superuser);self.assertFalse(create_roles)
                self.assertFalse(db.execute("SELECT has_table_privilege(current_user,'page_validation_requirements','DELETE,TRUNCATE')").fetchone()[0])
        self.assertNotEqual(*identities)
        with psycopg.connect(logins['application'],autocommit=True) as db:
            db.execute('INSERT INTO page_validation_enrollments VALUES (%s)',('d'*64,))
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                db.execute('INSERT INTO page_validation_decisions SELECT * FROM page_validation_decisions')

    def test_catalog_rehearsal_runs_with_restricted_application_login(self):
        from app.postgres import PostgresRepository
        from tools.validate_page_validation_upgrade import catalog_rehearsal,provision_runtime_logins
        logins=provision_runtime_logins()
        application=object.__new__(PostgresRepository);application.database_url=logins['application']
        result=catalog_rehearsal(application,self.output)
        self.assertTrue(result['later_write_preserved'])
        self.assertTrue(result['controlled_fixture'])
        self.assertIn('snapshot_id',result['publication'])




class PublicationRetryTest(unittest.TestCase):
    setUp=catalog_tests.CatalogProjectionTest.setUp
    project=catalog_tests.CatalogProjectionTest.project

    def test_snapshot_commit_before_ack_can_resume_without_duplicate_publication(self):
        import time
        from app.catalog_projection import dispatch_catalog,publish_catalog
        from app.job_queue import LeaseLost
        from app.snapshot import read_snapshot
        self.repo.put_reviewed_opportunity(self.item)
        self.project()
        dispatch_catalog(self.repo,self.path,int(time.time())+60)
        initial=self.queue.claim(['catalog_publish'])
        first=publish_catalog(self.repo,initial,self.path)
        before=read_snapshot(self.path)
        # Model controller death after publishing, before acknowledging its queue lease.
        self.queue.clock=lambda:initial['lease_until']+1
        resumed=self.queue.claim(['catalog_publish'])
        self.assertNotEqual(resumed['lease_token'],initial['lease_token'])
        with self.assertRaises(LeaseLost):self.queue.finish(initial)
        second=publish_catalog(self.repo,resumed,self.path)
        self.assertEqual(first['snapshot_id'],second['snapshot_id'])
        self.assertEqual(read_snapshot(self.path),before)
        self.queue.finish(resumed)
        self.assertEqual(self.queue.get('catalog_publish')['state'],'succeeded')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class PublicationRetryPostgresTest(PublicationRetryTest):
    setUp=catalog_postgres.CatalogConcurrencyTest.setUp




class MigrationInterruptionTest(unittest.TestCase):
    setUp=migration_tests.LegacyPagesTest.setUp
    repository=migration_tests.LegacyPagesTest.repository

    def test_failure_before_cursor_commit_rolls_back_the_entire_batch(self):
        from app.page_validation_migration import migrate_legacy_pages
        with self.repo.connection() as db:
            db.execute('CREATE TABLE v12_interruption(enabled INTEGER NOT NULL)')
            db.execute('INSERT INTO v12_interruption VALUES (1)')
            if hasattr(db,'raw'):
                db.execute("""CREATE FUNCTION v12_interrupt() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
                    IF (SELECT enabled FROM v12_interruption)=1 THEN RAISE EXCEPTION 'v12 interrupted'; END IF;
                    RETURN NEW; END $$""")
                db.execute('CREATE TRIGGER v12_abort BEFORE INSERT ON ingestion_repair_cursors FOR EACH ROW EXECUTE FUNCTION v12_interrupt()')
            else:
                db.execute("""CREATE TRIGGER v12_abort BEFORE INSERT ON ingestion_repair_cursors
                    WHEN (SELECT enabled FROM v12_interruption)=1 BEGIN SELECT RAISE(ABORT,'v12 interrupted'); END""")
        with self.assertRaisesRegex(Exception,'v12 interrupted'):
            migrate_legacy_pages(self.repo,limit=2,apply=True)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_legacy_pages').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_repair_cursors').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0],3)
            db.execute('UPDATE v12_interruption SET enabled=0')
        first=migrate_legacy_pages(self.repo,limit=1,apply=True)
        second=migrate_legacy_pages(self.repo,limit=2,apply=True)
        self.assertEqual(len(first['pages'])+len(second['pages']),3)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_legacy_pages').fetchone()[0],3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_selections').fetchone()[0],0)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class MigrationInterruptionPostgresTest(MigrationInterruptionTest):
    repository=contracts.IngestionPostgresTest.repository
