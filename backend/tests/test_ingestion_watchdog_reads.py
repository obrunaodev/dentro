"""Watchdog observations must coexist with healthy heartbeat writes."""
import os
import unittest

from app.ingestion_admission_pool import admit_turn
from app.ingestion_supervisor import ExecutionRepository, _check_ownership, execution_locator
from app.job_queue import LeaseLost
from test_ingestion_admission_pool import AdmissionPoolAssertions
import test_ingestion_contracts as contracts


class WatchdogReadAssertions:
    subject = AdmissionPoolAssertions.subject
    job = AdmissionPoolAssertions.job

    def owned_turn(self):
        subject = self.subject('heartbeat-overlap')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'batch': 1})
        self.assertTrue(turn['admitted'])
        return job, turn

    def test_healthy_writer_does_not_make_watchdog_lose_ownership(self):
        job, turn = self.owned_turn()
        execution = ExecutionRepository(execution_locator(self.repo))
        with self.repo.connection() as writer:
            if hasattr(writer, 'raw'):
                writer.execute('SELECT id FROM worker_jobs WHERE id=? FOR UPDATE', (job['id'],))
            else:
                writer.execute('BEGIN IMMEDIATE')
            _check_ownership(execution, job, turn)

    def test_revoked_job_is_still_rejected_by_observer(self):
        job, turn = self.owned_turn()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE id=?", (job['id'],))
        with self.assertRaises(LeaseLost):
            _check_ownership(ExecutionRepository(execution_locator(self.repo)), job, turn)

    def test_expired_physical_turn_is_still_rejected(self):
        job, turn = self.owned_turn()
        with self.repo.connection() as db:
            db.execute('UPDATE processing_turns SET lease_until=0 WHERE id=?', (turn['id'],))
        with self.assertRaisesRegex(ValueError, 'physical execution lease'):
            _check_ownership(ExecutionRepository(execution_locator(self.repo)), job, turn)


class WatchdogReadSqliteTest(WatchdogReadAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class WatchdogReadPostgresTest(WatchdogReadAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
