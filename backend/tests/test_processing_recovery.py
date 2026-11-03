import json
import os
import unittest

from app.processing_recovery import backfill_recovery, recover_processing
from app.worker import process_job
from app.layout_jobs import _paths, validate_layout
import test_layout_jobs as layout_tests


class ProcessingRecoveryTest(unittest.TestCase):
    setUp = layout_tests.StagedLayoutTest.setUp
    register = layout_tests.StagedLayoutTest.register
    step = layout_tests.StagedLayoutTest.step
    prepare = layout_tests.StagedLayoutTest.prepare
    convert = layout_tests.StagedLayoutTest.convert

    def expire(self, job):
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET max_attempts=attempts,lease_until=0 WHERE id=?', (job['id'],))
        self.queue.claim(['unrelated'])
        recovery = self.queue.claim(['processing_recovery'])
        self.assertIsNotNone(recovery)
        return recovery

    def status(self, key):
        with self.repo.connection() as db:
            return db.execute('SELECT status FROM extraction_documents WHERE archive_key=?', (key,)).fetchone()['status']

    def test_final_layout_lease_expiry_durably_releases_dependency(self):
        document, layout = self.prepare()
        recovery = self.expire(layout)
        self.assertEqual(self.status(document['archive_key']), 'waiting_layout')
        self.assertEqual(process_job(self.repo, self.queue, recovery, str(self.root / 'public.json')), 'succeeded')
        self.assertEqual(self.status(document['archive_key']), 'quarantined')
        self.assertEqual(self.queue.get(layout['job_key'])['state'], 'dead')
        self.assertTrue(_paths(layout['job_key'])[0].exists())
        self.assertTrue((self.root / 'source-archive' / document['archive_key']).exists())
        with self.repo.connection() as db:
            stored = db.execute('SELECT validation FROM document_processing WHERE digest=?', (document['sha256'],)).fetchone()
        self.assertEqual(json.loads(stored['validation'])['stage_failure']['job_id'], layout['id'])

    def test_failed_ocr_is_reconciled_without_deleting_page_versions(self):
        document, layout = self.prepare()
        self.queue.cancel(layout)
        self.queue.enqueue('document_ocr', 'failed-ocr', {'archive_key': document['archive_key'], 'page': 1})
        ocr = self.queue.claim(['document_ocr'])
        with self.repo.connection() as db:
            db.execute("UPDATE extraction_documents SET status='waiting_ocr' WHERE archive_key=?", (document['archive_key'],))
            before = [dict(row) for row in db.execute('SELECT * FROM document_page_versions')]
        recovery = self.expire(ocr)
        self.assertEqual(recover_processing(self.repo, recovery)['status'], 'quarantined')
        with self.repo.connection() as db:
            self.assertEqual([dict(row) for row in db.execute('SELECT * FROM document_page_versions')], before)

    def test_crash_after_committed_validation_keeps_successful_document(self):
        document, layout = self.prepare()
        self.convert(layout); self.queue.finish(layout)
        validation = self.queue.claim(['layout_validation'])
        validate_layout(self.repo, validation)
        recovery = self.expire(validation)
        self.assertEqual(recover_processing(self.repo, recovery)['status'], 'checkpointed')
        self.assertNotEqual(self.status(document['archive_key']), 'quarantined')

    def test_explicit_retry_supersedes_old_recovery_task(self):
        document, layout = self.prepare()
        recovery = self.expire(layout)
        self.assertTrue(self.queue.retry(layout['id']))
        self.assertEqual(recover_processing(self.repo, recovery)['status'], 'superseded')
        self.assertEqual(self.status(document['archive_key']), 'waiting_layout')

    def test_legacy_dead_jobs_receive_only_one_recovery_task(self):
        _, layout = self.prepare()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',lease_token=NULL,lease_until=NULL WHERE id=?", (layout['id'],))
        self.assertEqual(backfill_recovery(self.repo, self.queue), 1)
        self.assertEqual(backfill_recovery(self.repo, self.queue), 0)
        recovery = self.queue.claim(['processing_recovery'])
        self.assertEqual(recover_processing(self.repo, recovery)['status'], 'quarantined')
        self.queue.finish(recovery)
        self.assertEqual(backfill_recovery(self.repo, self.queue), 0)

    def test_failed_first_page_inspection_is_visible_and_retryable(self):
        from app.workspace_triage import _store_triage
        document = self.register()
        self.queue.enqueue('document_triage', 'triage', {'archive_key': document['archive_key']}, max_attempts=1)
        inspection = self.queue.claim(['document_triage'])
        recovery = self.expire(inspection)
        self.assertEqual(recover_processing(self.repo, recovery)['status'], 'quarantined')
        self.queue.finish(recovery)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT status FROM workspace_triage').fetchone()['status'], 'recovery_needed')
        self.assertTrue(self.queue.retry(inspection['id']))
        retried = self.queue.claim(['document_triage'])
        _store_triage(self.repo, retried, document['archive_key'],
                      {'check': {'accepted': True}, 'document_kind': 'unclassified'})
        self.queue.finish(retried)
        self.assertEqual(self.status(document['archive_key']), 'pending')

    def test_saved_validation_without_resume_is_recovered_to_completion(self):
        from app.extraction_jobs import extract_archive
        document, layout = self.prepare()
        self.convert(layout); self.queue.finish(layout)
        validation = self.queue.claim(['layout_validation'])
        validate_layout(self.repo, validation)
        original_resume = self.queue.claim(['document_resume'])
        self.queue.cancel(original_resume)
        recovery = self.expire(validation)
        self.assertEqual(recover_processing(self.repo, recovery)['status'], 'checkpointed')
        self.queue.finish(recovery)
        resume = self.queue.claim(['document_resume'])
        self.assertIsNotNone(resume)
        self.assertEqual(extract_archive(self.repo, resume)['status'], 'extracted')
        self.queue.finish(resume)
        self.assertEqual(self.status(document['archive_key']), 'extracted')

    def test_normal_exhaustion_commits_recovery_with_the_failed_job(self):
        document = self.register()
        with self.repo.connection() as db:
            key = db.execute('SELECT job_key FROM extraction_documents WHERE archive_key=?', (document['archive_key'],)).fetchone()['job_key']
        self.queue.enqueue('extraction', key, {'archive_key': document['archive_key']}, max_attempts=1)
        extraction = self.queue.claim(['extraction'])
        self.queue.finish(extraction, 'PDF parser failed')
        recovery = self.queue.claim(['processing_recovery'])
        self.assertEqual(recover_processing(self.repo, recovery)['status'], 'quarantined')
        self.assertEqual(self.status(document['archive_key']), 'quarantined')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PostgresProcessingRecoveryTest(ProcessingRecoveryTest):
    def setUp(self):
        import uuid
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        from app.job_queue import JobQueue
        super().setUp()
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        schema = 'recovery_' + uuid.uuid4().hex
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
        self.queue = JobQueue(self.repo)
