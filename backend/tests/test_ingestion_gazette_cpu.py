import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.ingestion_admission_pool import admit_turn, ready_subject
from app.ingestion_gazette import schedule_edition
from app.ingestion_gazette_cpu import index_edition_cpu
from app.ingestion_controlled_process import run_controlled_process
from app.job_queue import Acknowledged
from test_ingestion_admission_pool import AdmissionPoolAssertions
from test_ingestion_gazette import GazetteAssertions
import test_ingestion_contracts as contracts


class GazetteCpuAssertions:
    prepare = GazetteAssertions.prepare
    act = GazetteAssertions.act

    def claim_edition(self, index=None):
        schedule_edition(self.repo, self.index if index is None else index)
        return self.queue.claim(['ingestion_gazette'], lease_seconds=150)

    def test_edition_uses_finite_supervised_turns_and_resumes_page_nine(self):
        self.prepare([self.act('A' + str(index)) for index in range(9)])
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}):
            self.assertEqual(index_edition_cpu(self.repo, self.claim_edition()), Acknowledged('ready'))
            self.assertEqual(index_edition_cpu(self.repo, self.claim_edition()), Acknowledged('complete'))
        with self.repo.connection() as db:
            turns = db.execute('SELECT state,payload,process_receipt FROM processing_turns').fetchall()
            self.assertEqual(len(turns), 2)
            self.assertTrue(all(turn['state'] == 'finished' and json.loads(turn['process_receipt'])['confirmed_exit'] for turn in turns))
            self.assertEqual({json.loads(turn['payload'])['input']['first'] for turn in turns}, {1, 9})
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_pages').fetchone()[0], 9)

    def test_capacity_yield_does_not_spend_unknown_date_preview_budget(self):
        self.prepare([self.act()], date=None)
        for index in range(2):
            subject = ready_subject(self.repo, 'inspection', 'busy-' + str(index), {'revision': 1}, 'source')
            job = AdmissionPoolAssertions.job(self, subject)
            admit_turn(self.repo, job, subject, 'native', {'digest': str(index)})
        self.assertEqual(index_edition_cpu(self.repo, self.claim_edition()), Acknowledged('deferred'))
        with self.repo.connection() as db:
            row = db.execute('SELECT budget FROM discovery_records WHERE source_id=? AND record_key=?',
                (self.source, self.record['record_key'])).fetchone()
        self.assertEqual(json.loads(row['budget'])['file_previews'], 0)

    def test_cached_pages_release_unlaunched_slot_after_atomic_ack(self):
        self.prepare([self.act()])
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}):
            index_edition_cpu(self.repo, self.claim_edition())
            from app.ingestion_gazette import register_edition
            other = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'another-partition')
            with patch('app.ingestion_gazette_execution.run_controlled_process', side_effect=AssertionError('Cache must avoid another child')):
                self.assertEqual(index_edition_cpu(self.repo, self.claim_edition(other)), Acknowledged('complete'))
        with self.repo.connection() as db:
            rows = db.execute('SELECT state,process_receipt FROM processing_turns').fetchall()
        self.assertEqual(len(rows), 2)
        receipts = [json.loads(row['process_receipt']) for row in rows]
        self.assertTrue(all(row['state'] == 'finished' for row in rows))
        self.assertEqual(sum(receipt.get('process_started') is False for receipt in receipts), 1)

    def test_exhausted_index_does_not_reserve_a_ready_scheduler_position(self):
        self.prepare([self.act()])
        job = self.claim_edition()
        job['max_attempts'] = 1
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET max_attempts=1 WHERE id=?', (job['id'],))
        def process(repo, job, turn, command):
            return run_controlled_process(repo, job, turn, [sys.executable, '-c', 'raise SystemExit(1)'])
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_execution.run_controlled_process', side_effect=process):
            self.assertEqual(index_edition_cpu(self.repo, job), Acknowledged('blocked'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM ingestion_subjects').fetchone()[0], 'failed')
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0], 'dead')


class GazetteCpuSqliteTest(GazetteCpuAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class GazetteCpuPostgresTest(GazetteCpuSqliteTest):
    repository = contracts.IngestionPostgresTest.repository
