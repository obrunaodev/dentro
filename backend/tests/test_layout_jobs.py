import gzip
import json
import os
import unittest
import uuid
from unittest import TestCase
from unittest.mock import patch

from pypdf import PdfReader

from app.extraction_jobs import extract_archive
from app.layout_jobs import advance_layout, validate_layout, _paths, LayoutBackpressure, check_layout_capacity
from app.document_pipeline import stored_document
from app.worker import process_job
import test_document_pipeline as pipeline_tests


class StagedLayoutTest(TestCase):
    def test_full_layout_queue_leaves_preparation_jobs_unclaimed(self):
        from app.worker import claim_preparation
        self.queue.enqueue('document_layout', 'full-layout', {})
        self.queue.enqueue('catalog_extraction', 'waiting-input', {})
        with patch.dict(os.environ, {'DENTRO_LAYOUT_QUEUE_LIMIT': '2'}):
            self.assertIsNone(claim_preparation(self.queue, 0))
        job = self.queue.get('waiting-input')
        self.assertEqual(job['state'], 'queued')
        self.assertEqual(job['attempts'], 0)

    setUp = pipeline_tests.ProgressiveDocumentTest.setUp
    register = pipeline_tests.ProgressiveDocumentTest.register
    step = pipeline_tests.ProgressiveDocumentTest.step

    def setUp(self):
        pipeline_tests.ProgressiveDocumentTest.setUp(self)
        env = patch.dict(os.environ, {'DENTRO_STAGED_LAYOUT': '1', 'DENTRO_SEPARATE_OCR': '1',
                                    'DENTRO_STAGE_RESERVE_BYTES': '0', 'DENTRO_LAYOUT_QUEUE_LIMIT': '32'})
        env.start(); self.addCleanup(env.stop)

    def prepare(self):
        document = self.register(text='Cargo   Vagas   Salario\nAnalista   2   5000')
        result = self.step()
        self.assertEqual(result['status'], 'waiting_layout')
        return document, self.queue.claim(['document_layout'])

    def convert(self, job):
        # The converter is the external model boundary. Everything from real PDF
        # preparation to leased persistence and independent validation runs normally.
        def conversion(path, start, end):
            self.assertEqual(len(PdfReader(path).pages), len(job['payload']['pages']))
            return [{'page': number, 'text': 'Official role Analista offers 2 positions and salary 5000 reais.',
                     'extraction_method': 'docling', 'layout': {'export_revision': 2,
                        'blocks': [{'prov': [{'page_no': number}]}]}} for number in range(start, end + 1)]
        with patch('app.layout_text.convert_pages', side_effect=conversion):
            return advance_layout(self.repo, job)

    def test_cpu_prepares_without_loading_models_then_validation_hands_back(self):
        document, job = self.prepare()
        self.assertIsNotNone(job)
        self.assertEqual(self.convert(job)['layout_pages'], [1, 2])
        self.queue.finish(job)
        validation = self.queue.claim(['layout_validation'])
        validate_layout(self.repo, validation)
        self.queue.finish(validation)
        self.assertFalse(any((self.root / 'stage-spool').glob('*.pdf')))
        self.assertFalse(any((self.root / 'stage-spool').glob('*.json.gz')))
        resume = self.queue.claim(['document_resume'])
        result = extract_archive(self.repo, resume)
        self.assertEqual(result['status'], 'extracted')
        self.assertEqual(stored_document(self.repo, document['sha256'])['validation']['accepted_pages'], 2)

    def test_validation_retry_after_spool_cleanup_uses_canonical_evidence(self):
        _, job = self.prepare(); self.convert(job); self.queue.finish(job)
        validation = self.queue.claim(['layout_validation'])
        validate_layout(self.repo, validation)
        self.assertTrue(validate_layout(self.repo, validation)['already_checkpointed'])
        self.assertTrue(advance_layout(self.repo, job)['already_checkpointed'])

    def test_corrupted_prepared_pdf_never_reaches_converter(self):
        _, job = self.prepare()
        prepared, _ = _paths(job['job_key'])
        prepared.write_bytes(b'%PDF-corrupted')
        with self.assertRaisesRegex(Exception, 'integrity'):
            advance_layout(self.repo, job)

    def test_wrong_gpu_page_boundaries_preserve_failed_evidence(self):
        document, job = self.prepare()
        with patch('app.layout_text.convert_pages', return_value=[]):
            advance_layout(self.repo, job)
        self.queue.finish(job)
        validation = self.queue.claim(['layout_validation'])
        validate_layout(self.repo, validation)
        with self.repo.connection() as db:
            rows = db.execute("SELECT validation FROM document_page_versions WHERE stage='layout'").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(not json.loads(row['validation'])['accepted'] for row in rows))

    def test_capacity_defers_without_spending_attempts(self):
        for number in range(2):
            self.queue.enqueue('document_layout', 'full-' + str(number), {})
        with patch.dict(os.environ, {'DENTRO_LAYOUT_QUEUE_LIMIT': '2'}):
            with self.assertRaises(LayoutBackpressure):
                check_layout_capacity(self.repo)
            document = self.register()
            from app.extraction_jobs import dispatch_extraction
            import time
            dispatch_extraction(self.repo, self.queue, int(time.time()) + 100)
            job = self.queue.claim(['extraction'])
            self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'public.json')), 'deferred')
            self.assertEqual(self.queue.get(job['job_key'])['attempts'], 0)

    def test_unreadable_result_is_retained_for_retry(self):
        _, job = self.prepare(); self.convert(job); self.queue.finish(job)
        validation = self.queue.claim(['layout_validation'])
        prepared, output = _paths(job['job_key'])
        output.write_bytes(gzip.compress(json.dumps({'pages': []}).encode()))
        with self.assertRaisesRegex(Exception, 'staged layout'):
            validate_layout(self.repo, validation)
        self.assertTrue(prepared.exists()); self.assertTrue(output.exists())

    def test_preparation_deduplicates_pending_batches(self):
        document, job = self.prepare()
        from app.layout_jobs import prepare_layout
        from app.document_pipeline import _page_versions
        source = str(self.root / 'source-archive' / document['archive_key'])
        prepare_layout(self.repo, job, source, document['sha256'], _page_versions(self.repo, document['sha256']))
        with self.repo.connection() as db:
            count = db.execute("SELECT COUNT(*) AS count FROM worker_jobs WHERE kind='document_layout'").fetchone()['count']
        self.assertEqual(count, 1)

    def test_provenance_restores_original_pdf_page_numbers(self):
        from app.layout_jobs import _restore_provenance
        layout = {'blocks': [{'prov': [{'page_no': 1}]}],
                  'tables': [{'prov': [{'page_no': 2}]}]}
        _restore_provenance(layout, [5, 6])
        self.assertEqual(layout['blocks'][0]['prov'][0]['page_no'], 5)
        self.assertEqual(layout['tables'][0]['prov'][0]['page_no'], 6)

    def test_expired_gpu_lease_cannot_publish_a_validation_job(self):
        _, job = self.prepare()
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        from app.job_queue import LeaseLost
        with self.assertRaises(LeaseLost):
            self.convert(job)
        self.assertIsNone(self.queue.claim(['layout_validation']))

    def test_layout_resume_survives_an_early_parent_status_update(self):
        document, job = self.prepare(); self.convert(job); self.queue.finish(job)
        validation = self.queue.claim(['layout_validation'])
        validate_layout(self.repo, validation)
        self.queue.finish(validation)
        # The original extraction job might acknowledge after GPU validation.
        # Its waiting-layout write must preserve the validator's newer status.
        with self.repo.connection() as db:
            db.execute("UPDATE extraction_documents SET status=CASE WHEN ?='waiting_layout' THEN status ELSE ? END WHERE archive_key=?",
                       ('waiting_layout', 'waiting_layout', document['archive_key']))
            status = db.execute('SELECT status FROM extraction_documents WHERE archive_key=?', (document['archive_key'],)).fetchone()['status']
        self.assertEqual(status, 'extracted_partial')

    def test_simultaneous_preparers_cannot_exceed_queue_capacity(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.extraction_jobs import dispatch_extraction
        import time
        for number in range(2):
            self.register(text=f'Cargo   Vagas   Salario Analista {number + 1}   5000',
                          url=f'https://publisher.example.org/notice-{number}.pdf')
        dispatch_extraction(self.repo, self.queue, int(time.time()) + 100)
        jobs = [self.queue.claim(['extraction']) for _ in range(2)]
        with patch.dict(os.environ, {'DENTRO_LAYOUT_QUEUE_LIMIT': '2'}), ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda job: process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), jobs))
        self.assertEqual(sorted(outcomes), ['deferred', 'succeeded'])
        with self.repo.connection() as db:
            count = db.execute("SELECT COUNT(*) AS count FROM worker_jobs WHERE kind='document_layout'").fetchone()['count']
        self.assertEqual(count, 1)

    def test_exhausted_layout_job_exposes_quarantine_and_retains_its_file(self):
        document, job = self.prepare()
        prepared, _ = _paths(job['job_key'])
        prepared.write_bytes(b'%PDF-corrupted')
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET max_attempts=1 WHERE id=?', (job['id'],))
        job['max_attempts'] = 1
        self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'retry')
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'dead')
        self.assertEqual(stored_document(self.repo, document['sha256'])['status'], 'quarantined')
        self.assertTrue(prepared.exists())

    def test_gpu_continuations_precede_older_catalog_and_bulk_jobs(self):
        from app.worker import claim_preparation
        self.queue.enqueue('extraction', 'old-bulk', {}, available_at=1)
        self.queue.enqueue('catalog_extraction', 'old-catalog', {}, available_at=2)
        self.queue.enqueue('document_resume', 'new-continuation', {})
        continuation = claim_preparation(self.queue, 0)
        self.assertEqual(continuation['kind'], 'document_resume')
        self.queue.finish(continuation)
        catalog = claim_preparation(self.queue, 1)
        self.assertEqual(catalog['kind'], 'catalog_extraction')
        self.queue.finish(catalog)
        self.assertEqual(claim_preparation(self.queue, 3)['kind'], 'extraction')

    def test_new_input_cannot_take_capacity_reserved_for_a_continuation(self):
        self.queue.enqueue('document_resume', 'pending-continuation', {})
        self.register(text='Cargo   Vagas   Salario Analista   2   5000')
        from app.extraction_jobs import dispatch_extraction
        import time
        dispatch_extraction(self.repo, self.queue, int(time.time()) + 100)
        job = self.queue.claim(['extraction'])
        self.assertEqual(process_job(self.repo, self.queue, job, str(self.root / 'catalog.json')), 'deferred')
        self.assertIsNone(self.queue.claim(['document_layout']))


    def test_exhausted_layout_jobs_do_not_reserve_runnable_capacity(self):
        for number in range(16):
            self.queue.enqueue('document_layout', 'dead-layout-' + str(number), {})
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='document_layout'")
        check_layout_capacity(self.repo)
        self.register()
        self.assertEqual(self.step()['status'], 'extracted')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PostgresStagedLayoutTest(StagedLayoutTest):
    def setUp(self):
        super().setUp()
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        from app.job_queue import JobQueue
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        schema = 'staged_' + uuid.uuid4().hex
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
        self.queue = JobQueue(self.repo)
