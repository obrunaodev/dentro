import hashlib
import os
import unittest

from app.ingestion_fetch import begin_fetch, complete_fetch, request_fetch
from app.job_queue import Acknowledged, LeaseLost
import test_ingestion_contracts as contracts


class FetchAssertions:
    def fetch_document(self, value):
        digest = hashlib.sha256(value.encode()).hexdigest()
        return {'url': self.row('linked_resources', 'resource_key', self.resource)['url'],
                'sha256': digest, 'archive_key': 'source/' + digest, 'media_type': 'application/pdf'}

    def test_refresh_during_running_fetch_retains_one_continuation(self):
        request_fetch(self.repo, self.resource, 'source', 1)
        job = self.queue.claim(['ingestion_fetch'])
        execution = begin_fetch(self.repo, job)
        for _ in range(10):
            request_fetch(self.repo, self.resource, 'source', 2, force=True)
        self.assertEqual(self.queue.get(job['job_key'])['lease_token'], job['lease_token'])
        self.assertEqual(complete_fetch(self.repo, job, execution['id'], self.fetch_document('A')), Acknowledged('superseded'))
        current = self.row('ingestion_resource_state', 'resource_key', self.resource)
        self.assertEqual(current['completed_fetch'], 1)
        self.assertEqual(current['desired_fetch'], 11)
        latest_job = self.queue.claim(['ingestion_fetch'])
        latest = begin_fetch(self.repo, latest_job)
        self.assertEqual(latest['generation'], 11)
        complete_fetch(self.repo, latest_job, latest['id'], self.fetch_document('B'))
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))

    def test_normal_duplicate_requests_and_unchanged_bytes_do_not_repeat_work(self):
        for _ in range(10):
            self.assertEqual(request_fetch(self.repo, self.resource, 'source', 1), 1)
        job = self.queue.claim(['ingestion_fetch'])
        execution = begin_fetch(self.repo, job)
        complete_fetch(self.repo, job, execution['id'], self.fetch_document('A'))
        request_fetch(self.repo, self.resource, 'source', 1)
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))
        request_fetch(self.repo, self.resource, 'source', 1, force=True)
        job = self.queue.claim(['ingestion_fetch'])
        execution = begin_fetch(self.repo, job)
        complete_fetch(self.repo, job, execution['id'], self.fetch_document('A'))
        self.assertEqual(self.row('ingestion_resource_state', 'resource_key', self.resource)['raw_revision'], 1)

    def test_newer_freshness_floor_during_fetch_requires_another_check(self):
        request_fetch(self.repo, self.resource, 'source', 1)
        job = self.queue.claim(['ingestion_fetch'])
        execution = begin_fetch(self.repo, job)
        self.assertEqual(request_fetch(self.repo, self.resource, 'source', 2), 2)
        self.assertEqual(request_fetch(self.repo, self.resource, 'source', 2), 2)
        self.assertEqual(complete_fetch(self.repo, job, execution['id'], self.fetch_document('A')), Acknowledged('superseded'))
        following = self.queue.claim(['ingestion_fetch'])
        latest = begin_fetch(self.repo, following)
        self.assertEqual((latest['generation'], latest['input']['freshness_floor']), (2, 2))
        self.assertEqual(complete_fetch(self.repo, following, latest['id'], self.fetch_document('A')), Acknowledged('succeeded'))
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))

    def test_newer_freshness_floor_before_fetch_coalesces_into_same_check(self):
        self.assertEqual(request_fetch(self.repo, self.resource, 'source', 1), 1)
        self.assertEqual(request_fetch(self.repo, self.resource, 'source', 2), 1)
        job = self.queue.claim(['ingestion_fetch'])
        execution = begin_fetch(self.repo, job)
        self.assertEqual((execution['generation'], execution['input']['freshness_floor']), (1, 2))
        complete_fetch(self.repo, job, execution['id'], self.fetch_document('A'))
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))

    def test_expired_fetch_cannot_replace_current_bytes(self):
        request_fetch(self.repo, self.resource, 'source', 1)
        old = self.queue.claim(['ingestion_fetch'])
        execution = begin_fetch(self.repo, old)
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (old['id'],))
        replacement = self.queue.claim(['ingestion_fetch'])
        current = begin_fetch(self.repo, replacement)
        complete_fetch(self.repo, replacement, current['id'], self.fetch_document('B'))
        with self.assertRaises(LeaseLost):
            complete_fetch(self.repo, old, execution['id'], self.fetch_document('A'))
        state = self.row('ingestion_resource_state', 'resource_key', self.resource)
        self.assertEqual(state['raw_revision'], 1)


class IngestionFetchTest(FetchAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    row = contracts.IngestionContractsTest.row


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionFetchPostgresTest(FetchAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
    row = contracts.IngestionContractsTest.row
