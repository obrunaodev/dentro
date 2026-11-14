from postgres_fixtures import PostgreSQLFixture as LocalRepository
import hashlib
import json
import os
import tempfile
import unittest
import uuid
from unittest.mock import patch
from pathlib import Path

from app.extraction_jobs import (dispatch_extraction, extract_archive, extraction_summary,
                                 register_documents, scan_archives)
from app.job_queue import JobQueue, LeaseLost
from app.pdf_refresh import refresh_pdf_text
from app.pdf_text import ExtractionError


class ExtractionJobsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        environment = patch.dict(os.environ, {'DENTRO_DATA_DIR': folder.name,
            'DENTRO_PROGRESSIVE_EXTRACTION':'1','DENTRO_PROGRESSIVE_PUBLICATION':'1',
            'DENTRO_STAGED_LAYOUT':'0','DENTRO_SEPARATE_OCR':'0'})
        environment.start(); self.addCleanup(environment.stop)
        self.repo = LocalRepository(str(self.root / 'db.sqlite'))
        self.reopen = lambda: LocalRepository(str(self.root / 'db.sqlite'))
        self.queue = JobQueue(self.repo)
        body = (Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/mg_two_pages.pdf').read_bytes()
        digest = hashlib.sha256(body).hexdigest()
        self.key = 'fixture/' + digest
        target = self.root / 'source-archive' / self.key
        target.parent.mkdir(parents=True); target.write_bytes(body)
        self.document = {'url': 'https://publisher.example.org/notice.pdf', 'title': 'Edital',
                         'archive_key': self.key, 'sha256':digest, 'media_type': 'application/pdf', 'kind': 'edital',
                         'pages': [], 'status': 'needs_ocr'}
        self.observation = {'url': 'https://publisher.example.org/diary', 'title': 'Diário',
                            'documents': [self.document]}

    def job(self):
        register_documents(self.repo, [self.observation])
        dispatch_extraction(self.repo, self.queue, 2000000000)
        return self.queue.claim(['extraction'])

    def test_worker_extracts_archived_pages_before_any_chat_request(self):
        job = self.job()
        result = extract_archive(self.repo, job)
        self.assertEqual(result['status'], 'extracted_partial')
        self.assertEqual(result['total_pages'], 2)
        self.assertEqual(result['readable_pages'], 1)
        self.assertEqual(result['unresolved_pages'], [1])
        self.assertEqual([page['page'] for page in refresh_pdf_text(self.document,repo=self.repo)['pages']], [2])
        self.queue.finish(job)
        dispatch_extraction(self.repo, self.queue, 2000000100)
        self.assertIsNotNone(self.queue.claim(['extraction']))

    def test_explicit_history_can_reactivate_a_previously_excluded_archive(self):
        job = self.job()
        with self.repo.connection() as db:
            db.execute("UPDATE extraction_documents SET status='scope_excluded'")
        self.queue.cancel(job)
        observation = {**self.observation, 'source_definition': {'role': 'history'}, 'relationship': 'same_contest'}
        register_documents(self.repo, [observation])
        dispatch_extraction(self.repo, self.queue, 2000000100)
        resumed = self.queue.claim(['extraction'])
        self.assertIsNotNone(resumed)
        self.assertEqual(extract_archive(self.repo, resumed)['status'], 'extracted_partial')
        self.assertEqual(extraction_summary(self.repo)['statuses'][0]['documents'], 1)

    def test_duplicate_observations_share_one_extraction_record(self):
        register_documents(self.repo, [self.observation, self.observation])
        register_documents(self.repo, [self.observation])
        self.assertEqual(extraction_summary(self.repo)['statuses'][0]['documents'], 1)

    def test_expanded_catalog_can_reactivate_a_previously_excluded_archive(self):
        job = self.job()
        with self.repo.connection() as db:
            db.execute("UPDATE extraction_documents SET status='scope_excluded'")
        self.queue.cancel(job)
        document = {**self.document, 'title': 'Edital 01/2022', 'pages': [{'page': 1,
            'text': 'EDITAL 01/2022 DE ABERTURA DE INSCRIÇÕES. CONCURSO PÚBLICO.'}]}
        register_documents(self.repo, [{**self.observation, 'documents': [document]}])
        dispatch_extraction(self.repo, self.queue, 2000000100)
        self.assertIsNotNone(self.queue.claim(['extraction']))

    def test_unfinished_document_continuation_precedes_unstarted_backlog(self):
        job = self.job()
        self.assertEqual(job['priority'], 10)
        with self.repo.connection() as db:
            db.execute("UPDATE extraction_documents SET status='extracted_partial',processed_pages=1")
        self.queue.finish(job)
        dispatch_extraction(self.repo, self.queue, 2000000100)
        continued = self.queue.claim(['extraction'])
        self.assertEqual(continued['priority'], 20)

    def test_existing_queued_continuation_is_also_prioritized(self):
        job = self.job()
        self.queue.finish(job)
        self.queue.enqueue('extraction', job['job_key'], job['payload'], priority=10)
        with self.repo.connection() as db:
            db.execute("UPDATE extraction_documents SET status='extracted_partial',processed_pages=1")
        dispatch_extraction(self.repo, self.queue, 2000000100)
        self.assertEqual(self.queue.get(job['job_key'])['priority'], 20)

    def test_malformed_jobs_are_rejected_before_opening_archives(self):
        for job in (None, {}, {'payload': {'archive_key': '../private'}}):
            with self.assertRaises(ValueError):
                extract_archive(self.repo, job)

    def test_old_opening_notices_are_only_processed_for_explicit_historical_research(self):
        document = {**self.document, 'pages': [{'page': 1,
            'text': 'EDITAL Nº 1/2017 DE ABERTURA DE INSCRIÇÕES. CONCURSO PÚBLICO PARA PROVIMENTO DE CARGOS EFETIVOS.'}]}
        observation = {**self.observation, 'documents': [document]}
        register_documents(self.repo, [observation])
        self.assertEqual(extraction_summary(self.repo)['statuses'], [])
        register_documents(self.repo, [{**observation, 'relationship': 'same_contest', 'source_definition': {'role': 'history'}}])
        self.assertEqual(extraction_summary(self.repo)['statuses'][0]['documents'], 1)

    def test_old_amendments_are_excluded_but_recent_amendments_can_reference_old_notices(self):
        document = {**self.document, 'kind': 'amendment', 'title': '28/11/2018 - Edital n. 4 - Reabertura'}
        register_documents(self.repo, [{**self.observation, 'documents': [document]}])
        self.assertEqual(extraction_summary(self.repo)['statuses'], [])
        document = {**document, 'title': 'Retificação do edital 1/2017', 'published_at': '2026-10-01'}
        register_documents(self.repo, [{**self.observation, 'documents': [document]}])
        self.assertEqual(extraction_summary(self.repo)['statuses'][0]['documents'], 1)

    def test_legacy_out_of_window_jobs_are_cancelled_without_opening_the_pdf(self):
        job = self.job()
        with self.repo.connection() as db:
            document = {**json.loads(db.execute('SELECT document FROM extraction_documents').fetchone()['document']),
                        'title': '28/11/2018 - Retificação'}
            db.execute('UPDATE extraction_documents SET document=?', (json.dumps(document),))
        self.assertIsNone(extract_archive(self.repo, job))
        self.queue.cancel(job)
        self.assertEqual(extraction_summary(self.repo)['statuses'], [])
        dispatch_extraction(self.repo, self.queue, 2000000100)
        self.assertIsNone(self.queue.claim(['extraction']))

    def test_social_unproven_hosts_and_isolated_pages_are_never_scheduled(self):
        for changes in ({'url': 'https://youtube.com/watch'}, {'url': 'https://unknown.example.net/a.pdf'},
                        {'act_isolated': True}, {'kind': 'gazette_page'}, {'archive_key': '../private'}):
            register_documents(self.repo, [{**self.observation, 'documents': [{**self.document, **changes}]}])
        self.assertEqual(extraction_summary(self.repo)['statuses'], [])

    def test_corrupt_archive_does_not_become_readable(self):
        job = self.job()
        (self.root / 'source-archive' / self.key).write_bytes(b'%PDF corrupted')
        with self.assertRaises(ExtractionError):
            extract_archive(self.repo, job)
        self.assertEqual(extraction_summary(self.repo)['statuses'][0]['status'], 'pending')

    def test_expired_lease_cannot_publish_extraction_progress(self):
        job = self.job()
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        with self.assertRaises(LeaseLost):
            extract_archive(self.repo, job)
        self.assertEqual(extraction_summary(self.repo)['statuses'][0]['status'], 'pending')

    def test_legacy_archive_scan_keeps_its_cursor_after_restart(self):
        with self.repo.connection() as db:
            run = db.execute("INSERT INTO source_runs(source_id,status,checked_at,result) VALUES ('fixture','success','2026-10-31','{}')")
            db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                       (run.lastrowid, json.dumps(self.observation)))
        self.queue.enqueue('extraction_scan', 'scan', {})
        job = self.queue.claim(['extraction_scan'])
        self.assertEqual(scan_archives(self.repo, job)['observations_scanned'], 1)
        self.assertEqual(scan_archives(self.reopen(), job)['observations_scanned'], 0)
        self.assertEqual(extraction_summary(self.repo)['statuses'][0]['documents'], 1)

    def test_recovered_text_is_reclassified_once_without_rewriting_its_publication_date(self):
        with self.repo.connection() as db:
            run = db.execute("INSERT INTO source_runs(source_id,status,checked_at,result) VALUES ('fixture','success','2026-10-01T12:00:00Z','{}')")
            db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                       (run.lastrowid, json.dumps(self.observation)))
        job = self.job()
        for _ in range(4):
            result=extract_archive(self.repo,job)
            if result['status']=='extracted':break
        else:self.fail('CPU extraction did not finish within four bounded stages')
        self.queue.finish(job)
        from app.extraction_jobs import classify_archive
        classification=self.queue.claim(['document_classification'])
        self.assertIsNotNone(classification)
        classify_archive(self.repo,classification)
        repaired = [run for run in self.repo.source_runs() if run.get('collection_mode') == 'reclassification']
        self.assertEqual(len(repaired), 1)
        self.assertEqual(repaired[0]['checked_at'], '2026-10-01T12:00:00Z')
        observations = self.repo.source_observations(repaired[0]['id'])
        self.assertEqual(len(observations[0]['documents'][0]['pages']), 2)

    def test_dispatch_does_not_reset_exhausted_jobs(self):
        job = self.job()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead' WHERE id=?", (job['id'],))
        dispatch_extraction(self.repo, self.queue, 2000000100)
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'dead')
        self.assertIsNone(self.queue.claim(['extraction']))

    def test_lightweight_document_checks_do_not_require_pdf_metadata(self):
        register_documents(self.repo, [{'url': 'https://publisher.example.org', 'documents': [
            {'url': 'https://publisher.example.org/a.pdf', 'status': 'extraction_failed'}]}])
        self.assertEqual(extraction_summary(self.repo)['statuses'], [])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PostgresExtractionJobsTest(ExtractionJobsTest):
    def setUp(self):
        super().setUp()
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        schema = 'test_extraction_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
        self.reopen = lambda: PostgresRepository(self.repo.database_url)
        self.queue = JobQueue(self.repo)
