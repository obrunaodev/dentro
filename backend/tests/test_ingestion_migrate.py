import hashlib
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path

from app.ingestion_migrate import ReadOnlyRepository, apply_batch, preview
from app.ingestion_routes import RouteChanged, set_route
from app.job_queue import JobQueue
from app.repository import LocalRepository


class IngestionMigrationTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'fixture.sqlite'
        self.repo = self.repository()
        digest = hashlib.sha256(b'fixture').hexdigest()
        self.document = {'url': 'https://publisher.example.org/notice.pdf', 'sha256': digest,
                         'archive_key': 'source/' + digest, 'media_type': 'application/pdf'}
        with self.repo.connection() as db:
            for number in range(3):
                db.execute('INSERT INTO linked_resources(resource_key,source_id,url,document) VALUES (?,?,?,?)',
                    (f'resource-{number}', 'source', self.document['url'] + '?id=' + str(number),
                     json.dumps(self.document) if number != 1 else None))

    def repository(self):
        return LocalRepository(str(self.path))

    def test_preview_does_not_initialize_or_modify_schema(self):
        if hasattr(self.repo, 'database_url'):
            reader = ReadOnlyRepository(self.repo.database_url, self.path)
        else:
            reader = ReadOnlyRepository(None, self.path)
        result = preview(reader)
        self.assertEqual(result['writes'], 0)
        self.assertEqual(result['counts']['linked_resources'], 3)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_migrations').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_state').fetchone()[0], 0)
        with reader.connection() as db, self.assertRaises(Exception):
            db.execute("INSERT INTO ingestion_organizations VALUES ('forbidden','{}')")

    def test_apply_requires_paused_owner_and_drained_leases(self):
        with self.assertRaises(RouteChanged):
            apply_batch(self.repo, 'fixture')
        set_route(self.repo, 'shared-resources', 'legacy', 0, {'reason': 'compatibility installed'})
        queue = JobQueue(self.repo)
        queue.enqueue('document_links', 'legacy', {})
        job = queue.claim(['document_links'])
        set_route(self.repo, 'shared-resources', 'paused', 1, {'reason': 'pause'})
        with self.assertRaisesRegex(ValueError, 'drain'):
            apply_batch(self.repo, 'fixture')
        queue.cancel_superseded(job, 'maintenance drain')
        self.assertTrue(apply_batch(self.repo, 'fixture')['complete'])

    def test_backfill_is_resumable_idempotent_and_does_not_invent_ownership(self):
        set_route(self.repo, 'shared-resources', 'paused', 0, {'reason': 'fixture drained'})
        first = apply_batch(self.repo, 'fixture', batch_size=1)
        self.assertFalse(first['complete'])
        for _ in range(3):
            result = apply_batch(self.repo, 'fixture', batch_size=1)
        self.assertTrue(result['complete'])
        self.assertEqual(result['counts'], {'version_retained_ownership_unresolved': 2, 'awaiting_download': 1})
        self.assertEqual(apply_batch(self.repo, 'fixture')['counts'], result['counts'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM linked_resources').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], 0)

    def test_invalid_metadata_is_retained_as_unresolved(self):
        set_route(self.repo, 'shared-resources', 'paused', 0, {'reason': 'fixture'})
        with self.repo.connection() as db:
            db.execute("UPDATE linked_resources SET document='not-json' WHERE resource_key='resource-0'")
        result = apply_batch(self.repo, 'fixture')
        self.assertEqual(result['counts']['invalid_metadata'], 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT document FROM linked_resources WHERE resource_key='resource-0'").fetchone()[0], 'not-json')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionMigrationPostgresTest(IngestionMigrationTest):
    def repository(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        schema = 'ingestion_migration_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        return PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
