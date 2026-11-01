import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
import uuid

path = Path(__file__).resolve().parents[2] / 'tools/rebalance_extraction.py'
spec = importlib.util.spec_from_file_location('rebalance_extraction', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RebalanceTest(unittest.TestCase):
    def job(self, page, archive='source/digest', state='queued', attempts=0):
        return {'id': str(page) + archive, 'state': state, 'attempts': attempts,
                'payload': json.dumps({'archive_key': archive, 'page': page})}

    def test_pairing_keeps_archive_boundaries_and_page_order(self):
        jobs = [self.job(3), self.job(1), self.job(4), self.job(2, 'other/digest')]
        pairs = module.vision_pairs(jobs)
        self.assertEqual(len(pairs), 1)
        self.assertEqual([json.loads(job['payload'])['page'] for job in pairs[0]], [1, 3])

    def test_attempted_running_and_existing_batch_jobs_remain_independent(self):
        batched = self.job(4)
        batched['payload'] = json.dumps({'archive_key': 'source/digest', 'page': 4, 'pages': [4, 5]})
        jobs = [self.job(1), self.job(2, attempts=1), self.job(3, state='running'), batched]
        self.assertEqual(module.vision_pairs(jobs), [])

    def test_duplicate_page_identities_fail_closed(self):
        with self.assertRaises(ValueError):
            module.vision_pairs([self.job(1), self.job(1)])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class RebalancePostgresTest(unittest.TestCase):
    def test_preview_receipt_and_atomic_queue_updates(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from psycopg.rows import dict_row
        from app.postgres import PostgresRepository
        from app.job_queue import JobQueue
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        schema = 'rebalance_' + uuid.uuid4().hex
        with psycopg.connect(base, autocommit=True) as connection:
            connection.execute(f'CREATE SCHEMA {schema}')
        url = make_conninfo(base, options=f'-csearch_path={schema}')
        repo = PostgresRepository(url)
        queue = JobQueue(repo)
        digest = 'a' * 64
        key = 'fixture/' + digest
        for page in (1, 2):
            queue.enqueue('document_vision', f'documentvision:1:{digest}:{page}', {'archive_key': key, 'page': page})
        queue.enqueue('extraction', 'extract-fixture', {'archive_key': key})
        with repo.connection() as db:
            db.execute('''INSERT INTO extraction_documents(archive_key,job_key,document,status,updated_at)
                VALUES (?,?,?,'quarantined',?)''', (key, 'extract-fixture', '{"kind":"edital"}', int(time.time())))
            db.execute('''INSERT INTO document_page_versions
                (digest,page,stage,policy_version,payload,validation,created_at) VALUES (?,1,'layout',1,?,?,?)''',
                (digest, json.dumps({'layout': {'export_revision': 1}}),
                 json.dumps({'accepted': False, 'reason': 'numeric_evidence_missing'}), int(time.time())))
        with tempfile.TemporaryDirectory() as folder, psycopg.connect(url, row_factory=dict_row) as connection:
            self.assertEqual(module.rebalance(connection), {'vision_pairs': 1, 'legacy_documents': 1,
                                                           'catalog_jobs': 1, 'applied': False})
            receipt = Path(folder) / 'before.json'
            receipt.write_text('existing receipt')
            with self.assertRaises(FileExistsError):
                module.rebalance(connection, str(receipt))
            with repo.connection() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM worker_jobs WHERE state='queued'").fetchone()['n'], 3)
            receipt = Path(folder) / 'apply.json'
            result = module.rebalance(connection, str(receipt))
            self.assertTrue(result['applied'])
            self.assertEqual(len(json.loads(receipt.read_text())['jobs_before']), 3)
            with repo.connection() as db:
                jobs = db.execute('SELECT state,payload FROM worker_jobs ORDER BY job_key').fetchall()
                self.assertEqual(jobs[0]['state'], 'queued')
                self.assertEqual(json.loads(jobs[0]['payload'])['pages'], [1, 2])
                self.assertEqual(jobs[1]['state'], 'cancelled')
                self.assertEqual(db.execute("SELECT kind FROM worker_jobs WHERE job_key='extract-fixture'").fetchone()['kind'], 'catalog_extraction')
                self.assertEqual(db.execute('SELECT status FROM extraction_documents').fetchone()['status'], 'extracted_partial')
