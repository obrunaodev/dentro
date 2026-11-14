"""Recover exhausted current transport work without losing its unfinished frontier."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import unittest
from datetime import timedelta
from unittest.mock import patch
from urllib.error import URLError

from test_ingestion_blocked_daily import BlockedDailyAssertions, WallClock
import test_ingestion_contracts as contracts


class DeadListingRecoveryAssertions:
    setUp = BlockedDailyAssertions.setUp
    prepare = BlockedDailyAssertions.prepare
    record = BlockedDailyAssertions.record
    run_job = BlockedDailyAssertions.run_job
    select = BlockedDailyAssertions.select
    section_fixture = BlockedDailyAssertions.section_fixture
    refresh = BlockedDailyAssertions.refresh
    state = BlockedDailyAssertions.state
    request_turn = BlockedDailyAssertions.request_turn
    hierarchy_fixture = BlockedDailyAssertions.hierarchy_fixture
    drain_listing = BlockedDailyAssertions.drain_listing

    def exhaust(self, lane='current'):
        with self.repo.connection() as db:
            maximum = db.execute('SELECT max_attempts FROM worker_jobs WHERE job_key=?',
                                 ('listing:' + self.target['id'] + ':' + lane,)).fetchone()[0]
        with patch('collectors.sources.fetch', side_effect=URLError('temporarily offline')):
            for _ in range(maximum):
                # Make the actual durable retry eligible; no worker/domain result
                # is mocked, and its attempts/lease transitions still execute.
                with self.repo.connection() as db:
                    db.execute('UPDATE worker_jobs SET available_at=0 WHERE job_key=?',
                               ('listing:' + self.target['id'] + ':' + lane,))
                self.run_job(['ingestion_listing'])
        with self.repo.connection() as db:
            job = dict(db.execute('SELECT * FROM worker_jobs WHERE job_key=?',
                                  ('listing:' + self.target['id'] + ':' + lane,)).fetchone())
        self.assertEqual(job['state'], 'dead')
        self.assertEqual(job['attempts'], job['max_attempts'])
        return job

    def test_recovered_current_cycle_finishes_then_fetches_latest_window_promptly(self):
        body, _ = self.section_fixture()
        self.request_turn(token=WallClock.current.isoformat())
        self.exhaust()
        before = self.state()
        original = json.loads(before['payload'])['active_cycle']
        WallClock.current += timedelta(hours=23)
        self.assertEqual(self.request_turn(), before['desired_generation'])
        self.assertIsNone(self.queue.claim(['ingestion_listing']))
        WallClock.current += timedelta(hours=2)
        self.request_turn()
        resumed = self.state()
        self.assertEqual(json.loads(resumed['payload'])['active_cycle'], original)
        self.assertEqual(resumed['cursor'], before['cursor'])
        windows = []
        def fetch(url, **options):
            with self.repo.connection() as db:
                windows.append(json.loads(db.execute('SELECT payload FROM ingestion_listing_requests WHERE source_id=? AND lane=?',
                    (self.target['id'], 'current')).fetchone()[0])['active_cycle']['input']['window'])
            return body
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
            self.assertEqual(self.run_job(['ingestion_listing']), 'blocked')
        self.assertEqual(windows[0], original['input']['window'])
        self.assertGreater(windows[1]['to_date'], windows[0]['to_date'])
        self.assertIsNone(self.state()['checked_at'])
        self.assertIsNone(self.queue.claim(['ingestion_listing']))

    def test_repeated_failed_recovery_is_one_bounded_episode_per_day(self):
        self.section_fixture()
        self.request_turn(token=WallClock.current.isoformat())
        self.exhaust()
        WallClock.current += timedelta(days=2)
        self.request_turn()
        resumed = self.state()
        cycle = json.loads(resumed['payload'])['active_cycle']
        self.exhaust()
        dead = self.state()
        self.assertEqual(json.loads(dead['payload'])['active_cycle'], cycle)
        self.assertEqual(dead['desired_generation'], resumed['desired_generation'])
        WallClock.current += timedelta(hours=23)
        self.request_turn()
        self.assertIsNone(self.queue.claim(['ingestion_listing']))
        WallClock.current += timedelta(hours=2)
        self.request_turn()
        job = self.queue.claim(['ingestion_listing'])
        self.assertIsNotNone(job)
        self.assertEqual(job['attempts'], 1)
        self.assertEqual(json.loads(self.state()['payload'])['active_cycle'], cycle)

    def test_nonempty_json_frontier_resumes_then_latest_window_runs_without_daily_delay(self):
        from app.ingestion_registry import validate_reader_result
        from app.ingestion_storage import transaction
        entry = self.registry.get(self.source)
        entry['definition']['config']['pagination'] = {'parameter': 'page', 'page_size': 1}
        self.registry.revise(entry, entry['revision'], 'isolated declared pagination cohort')
        entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, entry, {'status': 'sample_validated', 'enumeration_verified': True})
        self.target = {**entry['definition'], 'id': self.source, 'registry_id': self.source}
        self.request_turn(token=WallClock.current.isoformat())
        first = json.dumps({'items': [self.record('first')], 'end': False}).encode()
        last = json.dumps({'items': [self.record('last', notice='02/2026')], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=first):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        self.exhaust()
        exhausted = self.state()
        self.assertEqual(json.loads(exhausted['cursor'])['page'], 2)
        WallClock.current += timedelta(hours=25)
        self.request_turn()
        self.assertEqual(self.state()['cursor'], exhausted['cursor'])
        with patch('collectors.sources.fetch', side_effect=[last, first, last]) as fetch:
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
            latest = self.state()
            self.assertIsNone(latest['cursor'])
            self.assertGreater(json.loads(latest['payload'])['active_cycle']['input']['window']['to_date'],
                               json.loads(exhausted['payload'])['active_cycle']['input']['window']['to_date'])
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
            self.assertEqual(self.run_job(['ingestion_listing']), 'idle')
        from urllib.parse import parse_qs, urlsplit
        self.assertEqual([parse_qs(urlsplit(call.args[0]).query)['page'][0] for call in fetch.call_args_list], ['2', '1', '2'])

    def test_forced_recovery_is_immediate_but_historical_exhaustion_does_not_auto_reset(self):
        body, _ = self.section_fixture()
        self.request_turn(token=WallClock.current.isoformat())
        self.exhaust()
        WallClock.current += timedelta(seconds=1)
        self.request_turn(token=WallClock.current.isoformat())
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(self.run_job(['ingestion_listing']), 'blocked')
        self.request_turn(lane='historical')
        self.exhaust('historical')
        historical = self.state('historical')
        WallClock.current += timedelta(days=2)
        self.assertEqual(self.request_turn(lane='historical'), historical['desired_generation'])
        self.assertEqual(self.state('historical')['cursor'], historical['cursor'])
        self.assertIsNone(self.queue.claim(['ingestion_listing']))


class DeadListingRecoverySqliteTest(DeadListingRecoveryAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class DeadListingRecoveryPostgresTest(DeadListingRecoveryAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
