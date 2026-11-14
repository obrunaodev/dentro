from postgres_fixtures import PostgreSQLFixture as LocalRepository
import os
import tempfile
import unittest
from pathlib import Path

from app.attachment_recovery import consolidate_attachments
from app.job_queue import JobQueue


class AttachmentRecoveryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.repo = LocalRepository(str(Path(folder.name) / 'test.sqlite'))
        self.queue = JobQueue(self.repo)

    def test_repeated_fetches_keep_one_job_and_distinct_origins(self):
        for key, origin, resource, kind in (
            ('old', 'a', 'r', 'document_link_attach'), ('new', 'a', 'r', 'contest_attach'),
            ('other-origin', 'b', 'r', 'contest_attach'), ('other-file', 'a', 's', 'contest_attach')):
            self.queue.enqueue(kind, key, {'origin_key': origin, 'resource_key': resource})
        self.assertEqual(consolidate_attachments(self.repo), {'duplicate_jobs': 1})
        self.assertEqual(consolidate_attachments(self.repo, True)['cancelled_jobs'], 1)
        self.assertEqual(self.queue.get('other-origin')['state'], 'queued')
        self.assertEqual(self.queue.get('other-file')['state'], 'queued')
        self.assertEqual(consolidate_attachments(self.repo, True)['cancelled_jobs'], 0)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM worker_jobs').fetchone()['n'], 4)

    def test_running_attachment_prevents_recovery(self):
        self.queue.enqueue('contest_attach', 'running', {'origin_key': 'a', 'resource_key': 'r'})
        self.queue.claim(['contest_attach'])
        with self.assertRaises(RuntimeError):
            consolidate_attachments(self.repo, True)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PostgresAttachmentRecoveryTest(AttachmentRecoveryTest):
    def setUp(self):
        import uuid
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        schema = 'test_attachments_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
        self.queue = JobQueue(self.repo)
