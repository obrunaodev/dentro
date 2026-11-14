"""Application stores require PostgreSQL; old SQLite artifacts remain explicit file inputs."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.postgres import open_repository,require_database_url
from app.ingestion_supervisor import ExecutionRepository,execution_locator


class RuntimeConfigurationTest(unittest.TestCase):
    def test_missing_or_sqlite_configuration_never_creates_a_database(self):
        with tempfile.TemporaryDirectory() as folder:
            for value in (None,'',' ','sqlite:///data.sqlite','/tmp/data.sqlite'):
                with self.subTest(value=value),self.assertRaises(ValueError):
                    open_repository(Path(folder),value)
            self.assertEqual(list(Path(folder).iterdir()),[])

    def test_worker_cannot_open_a_sqlite_execution_locator(self):
        with self.assertRaises(ValueError):ExecutionRepository({'sqlite_path':'/tmp/old.sqlite'})
        with self.assertRaises(ValueError):execution_locator(object())

    def test_integration_fixtures_never_inherit_the_runtime_database(self):
        import os
        from postgres_fixtures import PostgreSQLFixture
        with patch.dict(os.environ,{'DATABASE_URL':'postgresql://runtime.invalid/live'}):
            with patch.dict(os.environ):
                os.environ.pop('DENTRO_TEST_DATABASE_URL',None)
                with self.assertRaisesRegex(RuntimeError,'DENTRO_TEST_DATABASE_URL is required'):
                    PostgreSQLFixture('private-fixture')

    def test_readonly_legacy_input_must_be_explicit(self):
        from app.ingestion_migrate import ReadOnlyRepository
        with self.assertRaisesRegex(ValueError,'explicit legacy SQLite input'):
            ReadOnlyRepository(None)

    def test_invalid_connection_configuration_is_clear_and_redacted(self):
        with self.assertRaisesRegex(ValueError,'Invalid PostgreSQL DATABASE_URL') as caught:
            require_database_url('unknown_option=private-value')
        self.assertNotIn('private-value',str(caught.exception))

    def test_api_startup_without_database_url_does_not_create_a_store(self):
        import os,subprocess,sys
        with tempfile.TemporaryDirectory() as folder:
            environment=dict(os.environ);environment.pop('DATABASE_URL',None)
            environment['DENTRO_DATA_DIR']=folder
            result=subprocess.run([sys.executable,'-c','import app.main'],env=environment,capture_output=True,text=True,timeout=15)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('DATABASE_URL is required',result.stderr)
            self.assertFalse((Path(folder)/'development.sqlite3').exists())


class PostgreSQLIntegrationTest(unittest.TestCase):
    def setUp(self):
        from postgres_fixtures import PostgreSQLFixture
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.path=Path(self.folder.name)/'fixture.sqlite'
        self.repo=PostgreSQLFixture(self.path)

    def test_private_schema_reopens_without_sqlite_or_cross_fixture_data(self):
        from postgres_fixtures import PostgreSQLFixture
        user=self.repo.create_user('owner','private')
        self.repo.set_profile(user,'retained')
        reopened=PostgreSQLFixture(self.path)
        self.assertEqual(reopened.get_profile(user),'retained')
        other=PostgreSQLFixture(Path(self.folder.name)/'other')
        with other.connection() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0],0)
        with patch('sqlite3.connect',side_effect=AssertionError('Runtime opened SQLite')):
            runtime=open_repository(Path(self.folder.name),self.repo.database_url)
            with runtime.connection() as db:self.assertTrue(hasattr(db,'raw'))
        self.assertFalse(self.path.exists())

    def test_existing_manifest_is_preserved_and_still_readable(self):
        from app.ingestion_queue_manifest import create_manifest,capture_batch,assess_duplicates,manifest_summary
        path=Path(self.folder.name)/'frozen.sqlite'
        create_manifest(self.repo,path,'preserved',100)
        self.assertTrue(capture_batch(self.repo,path,'preserved')['complete'])
        self.assertTrue(assess_duplicates(path,'preserved')['complete'])
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        open_repository(Path(self.folder.name),self.repo.database_url)
        self.assertTrue(manifest_summary(path)['complete'])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),digest)

    def test_postgres_coverage_counters_are_json_integers(self):
        import json
        from app.ingestion_account_coverage import account_ingestion_coverage
        coverage=account_ingestion_coverage(self.repo,[])
        self.assertIs(type(coverage['catalog_publication']['desired_generations']),int)
        self.assertEqual(json.loads(json.dumps(coverage)),coverage)
