"""Recheck bounded current snapshots daily without claiming enumeration exhaustion."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.ingestion_discovery import reserve_inspection
from app.ingestion_listing import request_listing
from app.ingestion_record_context import require_record_context
import test_ingestion_section_heads as heads
import test_ingestion_institution_hierarchy as hierarchy
import test_ingestion_contracts as contracts


class WallClock(datetime):
    current = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz) if tz is not None else cls.current.replace(tzinfo=None)


class BlockedDailyAssertions:
    prepare = heads.SectionHeadAssertions.prepare
    record = heads.SectionHeadAssertions.record
    run_job = heads.SectionHeadAssertions.run_job
    select = heads.SectionHeadAssertions.select
    section_fixture = heads.SectionHeadAssertions.section_fixture
    refresh = heads.SectionHeadAssertions.refresh
    hierarchy_fixture = hierarchy.InstitutionHierarchyWorkerSqliteTest.hierarchy_fixture
    drain_listing = hierarchy.InstitutionHierarchyWorkerSqliteTest.drain_listing

    def setUp(self):
        WallClock.current = datetime.now(timezone.utc) + timedelta(days=1)
        clock = patch('app.ingestion_listing.datetime', WallClock)
        clock.start()
        self.addCleanup(clock.stop)
        seconds = patch('time.time', side_effect=lambda: WallClock.current.timestamp())
        seconds.start()
        self.addCleanup(seconds.stop)
        heads.SectionHeadAssertions.setUp(self)
        self.queue.clock = lambda: WallClock.current.timestamp()

    def request_turn(self, lane='current', token=None):
        return request_listing(self.repo, self.target['id'], self.target, lane=lane, refresh_token=token)

    def state(self, lane='current'):
        with self.repo.connection() as db:
            return dict(db.execute('SELECT * FROM ingestion_listing_requests WHERE source_id=? AND lane=?',
                                   (self.target['id'], lane)).fetchone())

    def test_daily_restart_keeps_unknown_coverage_and_spent_record_budget(self):
        body, contexts = self.section_fixture()
        before = self.state()
        self.assertEqual(before['state'], 'blocked')
        self.assertGreater(before['desired_generation'], before['applied_generation'])
        self.assertIsNone(before['checked_at'])
        self.assertEqual(self.run_job(['ingestion_admission']), 'waiting_inspection')
        job = self.queue.claim(['ingestion_inspection'])
        context = next(value for value in contexts if value['record_key'] == job['payload']['record_key'])
        reserve_inspection(self.repo, job, context['record_key'], context['record_revision'], {'page_fetches': 1})
        WallClock.current += timedelta(hours=23)
        self.assertEqual(self.request_turn(), before['desired_generation'])
        self.assertIsNone(self.queue.claim(['ingestion_listing']))
        WallClock.current += timedelta(hours=2)
        self.assertGreater(self.request_turn(), before['desired_generation'])
        with patch('collectors.sources.fetch', return_value=body) as fetch:
            self.assertEqual(self.run_job(['ingestion_listing']), 'blocked')
        self.assertEqual(fetch.call_count, 1)
        after = self.state()
        self.assertIsNone(after['checked_at'])
        self.assertGreater(after['desired_generation'], after['applied_generation'])
        self.assertEqual(self.request_turn(), after['desired_generation'])
        self.assertIsNone(self.queue.claim(['ingestion_listing']))
        with self.repo.connection() as db:
            require_record_context(db, context)
            row = db.execute('SELECT revision,budget FROM discovery_records WHERE record_key=?', (context['record_key'],)).fetchone()
            self.assertEqual(row['revision'], context['record_revision'])
            self.assertEqual(json.loads(row['budget'])['page_fetches'], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], 0)

    def test_force_is_immediate_but_historical_frontier_does_not_restart_daily(self):
        pages, fetch, self.target, _ = self.hierarchy_fixture()
        self.drain_listing(fetch)
        before = self.state()
        token = WallClock.current.isoformat()
        self.assertGreater(self.request_turn(token=token), before['desired_generation'])
        self.drain_listing(fetch)
        self.assertEqual(self.request_turn(token=token), self.state()['desired_generation'])
        self.assertIsNone(self.queue.claim(['ingestion_listing']))
        self.request_turn(lane='historical')
        self.drain_listing(fetch)
        historical = self.state('historical')
        self.assertEqual(historical['state'], 'blocked')
        self.assertIsNotNone(historical['cursor'])
        WallClock.current += timedelta(days=2)
        self.assertEqual(self.request_turn(lane='historical'), historical['desired_generation'])
        self.assertEqual(self.state('historical')['cursor'], historical['cursor'])
        self.assertIsNone(self.queue.claim(['ingestion_listing']))

    def test_legacy_blocked_row_gets_future_deadline_without_http_or_success_timestamp(self):
        body, _ = self.section_fixture()
        before = self.state()
        with self.repo.connection() as db:
            payload = json.loads(before['payload'])
            payload.pop('blocked_recheck_after', None)
            db.execute('UPDATE ingestion_listing_requests SET payload=? WHERE source_id=? AND lane=?',
                       (json.dumps(payload), self.target['id'], 'current'))
        WallClock.current += timedelta(days=10)
        with patch('collectors.sources.fetch', side_effect=AssertionError('No fetch before the diagnostic deadline')) as fetch:
            self.assertEqual(self.request_turn(), before['desired_generation'])
            self.assertIsNone(self.queue.claim(['ingestion_listing']))
            fetch.assert_not_called()
        current = self.state()
        self.assertIsNone(current['checked_at'])
        deadline = datetime.fromisoformat(json.loads(current['payload'])['blocked_recheck_after'])
        self.assertEqual(deadline, WallClock.current + timedelta(days=1))
        WallClock.current = deadline + timedelta(seconds=1)
        self.assertGreater(self.request_turn(), current['desired_generation'])
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(self.run_job(['ingestion_listing']), 'blocked')


class BlockedDailySqliteTest(BlockedDailyAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class BlockedDailyPostgresTest(BlockedDailyAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
