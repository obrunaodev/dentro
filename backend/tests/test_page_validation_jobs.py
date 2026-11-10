import json
import os
import tempfile
from pathlib import Path
import unittest

from app.ingestion_routes import capture_routes, set_route
from app.job_queue import JobQueue, LeaseLost
from app.page_validation_jobs import enqueue_validation, commit_validation
from app.page_validation_store import retain_candidate, retain_policy
from app.repository import LocalRepository


class ValidationCommitTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.repo = self.repository(str(Path(self.folder.name) / 'test.sqlite'))
        for route in ('shared-resources', 'source:test'):
            set_route(self.repo, route, 'v2', 0, {'reason': 'test'})
        with self.repo.connection() as db:
            candidate = retain_candidate(db, 'a'*64, 1, 'native', {'page':1,'text':'test'}, 'test', 'b'*64)
            policy = retain_policy(db, 'test', 'c'*64, 'test')
            fence = capture_routes(db, ['shared-resources','source:test'], 'v2')
        key = enqueue_validation(self.repo, candidate, policy, {'selection_generation':0}, fence, 'test')
        self.job = JobQueue(self.repo).claim(['ingestion_validation'])
        with self.repo.connection() as db:
            self.expected = dict(db.execute('SELECT * FROM page_validation_requests WHERE id=?',(key,)).fetchone())
        self.proposal = {'outcome':'accepted','reason':'test'}

    def repository(self, path):
        return LocalRepository(path)

    def test_atomic_commit_and_expired_duplicate(self):
        commit_validation(self.repo,self.job,self.expected,self.proposal,[])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT state FROM worker_jobs').fetchone()[0],'succeeded')
        with self.assertRaises(LeaseLost):
            commit_validation(self.repo,self.job,self.expected,self.proposal,[])

    def test_changed_request_commits_nothing(self):
        with self.repo.connection() as db:
            db.execute('UPDATE page_validation_requests SET generation=generation+1')
        with self.assertRaisesRegex(ValueError,'inputs advanced'):
            commit_validation(self.repo,self.job,self.expected,self.proposal,[])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],0)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ValidationPostgresCommitTest(ValidationCommitTest):
    def repository(self, path):
        from test_ingestion_contracts import IngestionPostgresTest
        return IngestionPostgresTest.repository(self, path)
