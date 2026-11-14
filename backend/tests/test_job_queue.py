from postgres_fixtures import PostgreSQLFixture as LocalRepository
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.job_queue import JobQueue, LeaseLost, verify_lease


class JobQueueTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = LocalRepository(str(Path(self.directory.name) / 'jobs.sqlite'))
        self.now = 1000
        self.queue = JobQueue(self.repo, lambda: self.now)

    def test_queued_and_running_work_is_deduplicated_and_completed_work_can_run_again(self):
        identifier = self.queue.enqueue('collection', 'shared', {'source': 'first'})
        self.assertIsNone(self.queue.enqueue('collection', 'shared', {'source': 'second'}))
        job = self.queue.claim(['collection'])
        self.assertEqual(job['id'], identifier)
        self.assertEqual(job['payload'], {'source': 'first'})
        self.assertIsNone(self.queue.claim(['collection']))
        self.assertIsNone(self.queue.enqueue('collection', 'shared', {'source': 'third'}))
        self.queue.finish(job)
        self.assertEqual(self.queue.enqueue('collection', 'shared', {'source': 'new'}), identifier)
        self.assertEqual(self.queue.claim(['collection'])['attempts'], 1)

    def test_expired_lease_can_be_reclaimed_and_old_owner_cannot_finish_or_renew(self):
        self.queue.enqueue('coverage', 'shared', {})
        previous = self.queue.claim(['coverage'], lease_seconds=2)
        self.now += 2
        current = self.queue.claim(['coverage'])
        self.assertNotEqual(previous['lease_token'], current['lease_token'])
        self.assertEqual(current['attempts'], 2)
        for action in (self.queue.finish, self.queue.renew, self.queue.cancel):
            with self.subTest(action=action.__name__), self.assertRaises(LeaseLost):
                action(previous)
        self.queue.finish(current)
        self.assertEqual(self.queue.get('shared')['state'], 'succeeded')

    def test_delayed_retries_exhaust_and_require_explicit_retry(self):
        self.queue.enqueue('coverage', 'shared', {}, max_attempts=2)
        first = self.queue.claim(['coverage'])
        self.queue.finish(first, 'Network failure')
        self.assertIsNone(self.queue.claim(['coverage']))
        self.now += 30
        second = self.queue.claim(['coverage'])
        self.queue.finish(second, 'Network failure')
        self.assertEqual(self.queue.get('shared')['state'], 'dead')
        self.assertIsNone(self.queue.enqueue('coverage', 'shared', {}))
        self.assertTrue(self.queue.retry(second['id']))
        self.assertEqual(self.queue.claim(['coverage'])['attempts'], 1)

    def test_crashed_worker_at_retry_limit_becomes_dead_without_being_claimed(self):
        self.queue.enqueue('coverage', 'shared', {}, max_attempts=1)
        self.queue.claim(['coverage'], lease_seconds=1)
        self.now += 1
        self.assertIsNone(self.queue.claim(['coverage']))
        self.assertEqual(self.queue.get('shared')['state'], 'dead')

    def test_kind_priority_due_time_and_manual_promotion_are_respected(self):
        self.queue.enqueue('coverage', 'coverage', {}, priority=100)
        self.queue.enqueue('collection', 'delayed', {'mode': 'backfill'}, available_at=2000)
        self.queue.enqueue('collection', 'daily', {}, priority=20)
        self.assertEqual(self.queue.claim(['collection'])['job_key'], 'daily')
        self.queue.promote('delayed', {'mode': 'daily'})
        promoted = self.queue.claim(['collection'])
        self.assertEqual(promoted['payload']['mode'], 'daily')
        self.assertEqual(promoted['priority'], 100)

    def test_separate_connections_claim_each_job_only_once(self):
        for index in range(20):
            self.queue.enqueue('coverage', str(index), {})
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = list(pool.map(lambda _: self.queue.claim(['coverage']), range(20)))
        self.assertEqual(len({job['id'] for job in jobs}), 20)

    def test_old_work_gets_a_turn_despite_continuous_priority_arrivals(self):
        self.queue.enqueue('collection', 'history', {'mode': 'backfill'}, priority=0)
        for index in range(5):
            self.queue.enqueue('collection', f'daily-{index}', {}, priority=20)
            current = self.queue.claim(['collection'])
            self.assertEqual(current['job_key'], f'daily-{index}')
            self.queue.finish(current)
            self.now += 60
        self.queue.enqueue('collection', 'fresh', {}, priority=100)
        self.assertEqual(self.queue.claim(['collection'])['job_key'], 'history')

    def test_catalog_preference_can_yield_to_oldest_bulk_work(self):
        self.queue.enqueue('extraction', 'bulk', {}, available_at=0)
        self.queue.enqueue('catalog_extraction', 'catalog', {})
        kinds = ['catalog_extraction', 'extraction']
        self.assertEqual(self.queue.claim(kinds, preferred_kind='catalog_extraction')['job_key'], 'catalog')
        self.assertEqual(self.queue.claim(kinds)['job_key'], 'bulk')
        with self.assertRaises(ValueError):
            self.queue.claim(kinds, preferred_kind='unknown')

    def test_expired_old_lease_recovers_ahead_of_new_priority_work(self):
        self.queue.enqueue('collection', 'history', {}, priority=0)
        previous = self.queue.claim(['collection'], lease_seconds=120)
        self.now += 300
        self.queue.enqueue('collection', 'daily', {}, priority=20)
        recovered = self.queue.claim(['collection'])
        self.assertEqual(recovered['id'], previous['id'])
        self.assertEqual(recovered['attempts'], 2)
        with self.assertRaises(LeaseLost):
            self.queue.finish(previous)

    def test_overdue_work_runs_oldest_first_without_claiming_future_or_other_kinds(self):
        self.queue.enqueue('coverage', 'other-kind', {}, available_at=0)
        self.queue.enqueue('collection', 'older', {}, priority=0)
        self.queue.enqueue('collection', 'future', {}, priority=100, available_at=2000)
        self.now += 1
        self.queue.enqueue('collection', 'newer', {}, priority=100)
        self.now += 300
        self.assertEqual(self.queue.claim(['collection'])['job_key'], 'older')
        self.assertEqual(self.queue.claim(['collection'])['job_key'], 'newer')
        self.assertIsNone(self.queue.claim(['collection']))

    def test_operational_listing_does_not_expose_tokens_or_payloads(self):
        self.queue.enqueue('coverage', 'private', {'private': 'research'})
        self.queue.claim(['coverage'])
        self.assertNotIn('lease_token', self.queue.list()[0])
        self.assertNotIn('payload', self.queue.list()[0])

    def test_result_persistence_rejects_an_expired_worker_inside_the_write_transaction(self):
        queue = JobQueue(self.repo)
        queue.enqueue('collection', 'fenced', {})
        stale = queue.claim(['collection'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (stale['id'],))
        current = queue.claim(['collection'])
        result = {'status': 'partial', 'checked_at': '2026-10-31T00:00:00Z', 'observations': []}
        with self.assertRaises(LeaseLost):
            self.repo.record_source_run('source', result, job_lease=stale)
        self.assertEqual(self.repo.source_runs(), [])
        self.repo.record_source_run('source', result, job_lease=current)
        self.assertEqual(len(self.repo.source_runs()), 1)
