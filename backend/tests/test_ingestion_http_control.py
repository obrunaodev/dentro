import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import format_datetime
from threading import Barrier
from urllib.error import HTTPError
from unittest.mock import patch

from app.ingestion_http_control import HostBackpressure, PublisherRequests, ingestion_http_scope
from app.ingestion_routes import capture_routes
from app.job_queue import LeaseLost
from collectors.deadline_fetch import fetch
from collectors.request_deadline import public_request_control
import test_ingestion_contracts as contracts


class HttpControlAssertions:
    def job(self, key, kind='ingestion_http_test'):
        with self.repo.connection() as db:
            routes = ['shared-resources', 'source:source'] if kind.startswith('ingestion_') else ['source:source']
            fence = capture_routes(db, routes, 'v2')
        self.queue.enqueue(kind, key, {'source_id': 'source', '_ingestion_fence': fence})
        return self.queue.claim([kind])

    def test_registry_validation_shares_ingestion_host_reservations(self):
        from collectors.sources import fetch as public_fetch
        control = PublisherRequests(self.repo, self.job('listing'))
        self.addCleanup(control.release)
        control.reserve('https://publisher.example.org/listing')
        registry_job = self.job('validation', 'source_validation')
        with patch('collectors.deadline_fetch._fetch') as network:
            with self.assertRaises(HostBackpressure), ingestion_http_scope(self.repo, registry_job):
                public_fetch('https://publisher.example.org/validation')
            network.assert_not_called()
        self.assertIsNone(public_request_control.get())

    def test_registry_worker_cooldown_preserves_reader_and_attempts(self):
        from pathlib import Path
        from app.bootstrap_discovery import initialize_discovery
        from app.worker import process_job
        from test_ingestion_admission import AdmissionAssertions
        AdmissionAssertions.prepare(self)
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        before = self.registry.get(self.source)
        self.queue.enqueue('source_validation', 'registry-wait', {'source_id': self.source})
        job = self.queue.claim(['source_validation'])
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_http_hosts(host,blocked_until) VALUES (?,?)',
                       ('publisher.example.org', time.time() + 60))
        with patch('collectors.deadline_fetch._fetch') as network:
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused'), 'waiting_publisher')
            network.assert_not_called()
        stored = self.queue.get('registry-wait')
        self.assertEqual(stored['state'], 'queued')
        self.assertEqual(stored['attempts'], 0)
        self.assertEqual(self.registry.get(self.source), before)

    def test_one_host_is_shared_across_jobs_and_other_hosts_progress(self):
        first, second = self.job('first'), self.job('second')
        a, b = PublisherRequests(self.repo, first), PublisherRequests(self.repo, second)
        self.addCleanup(a.release)
        self.addCleanup(b.release)
        a.reserve('https://Publisher.example.org/first')
        with self.assertRaises(HostBackpressure):
            b.reserve('https://publisher.example.org/second')
        b.reserve('https://another.example.org/first')
        a.release()
        b.reserve('https://publisher.example.org/second')

    def test_actual_transport_hook_paces_calls_and_restores_scope(self):
        job = self.job('pacing')
        clock = [time.time()]
        pauses = []
        def sleep(delay):
            pauses.append(delay)
            clock[0] += delay
        control = PublisherRequests(self.repo, job, clock=lambda: clock[0], sleep=sleep)
        self.addCleanup(control.release)
        token = public_request_control.set(control)
        try:
            with patch('collectors.deadline_fetch._fetch', return_value=b'body') as transport:
                self.assertEqual(fetch('https://publisher.example.org/one'), b'body')
                self.assertEqual(fetch('https://publisher.example.org/token', data=b'{}'), b'body')
                self.assertEqual(transport.call_count, 2)
            self.assertEqual(pauses, [1])
        finally:
            public_request_control.reset(token)
        self.assertIsNone(public_request_control.get())

    def test_retry_after_cooldown_is_shared_and_failure_is_not_hidden(self):
        first, second = self.job('limited'), self.job('waiting')
        a, b = PublisherRequests(self.repo, first), PublisherRequests(self.repo, second)
        self.addCleanup(a.release)
        self.addCleanup(b.release)
        with self.assertRaises(HTTPError), a.request('https://publisher.example.org/one', 20):
            raise HTTPError('https://publisher.example.org/one', 429, 'limited', {'Retry-After': '120'}, None)
        a.release()
        with self.assertRaises(HostBackpressure) as blocked:
            b.reserve('https://publisher.example.org/another')
        self.assertGreaterEqual(blocked.exception.delay, 119)
        b.reserve('https://another.example.org/one')

    def test_expired_reservation_recovers_without_stale_release_or_request(self):
        a = PublisherRequests(self.repo, self.job('old'))
        b = PublisherRequests(self.repo, self.job('new'))
        self.addCleanup(a.release)
        self.addCleanup(b.release)
        a.reserve('https://publisher.example.org/one')
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_http_hosts SET lease_until=0')
        b.reserve('https://publisher.example.org/two')
        a.release()
        with self.assertRaises(HostBackpressure):
            a.reserve('https://publisher.example.org/one')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT owner FROM ingestion_http_hosts').fetchone()[0], b.owner)

    def test_lost_queue_lease_cannot_make_a_request(self):
        job = self.job('expired')
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        with self.assertRaises(LeaseLost), ingestion_http_scope(self.repo, job):
            fetch('https://publisher.example.org/one')

    def test_retry_after_dates_and_bounds(self):
        from app.ingestion_http_control import _retry_delay
        now = time.time()
        for value, expected in [('999999', 3600), ('invalid', 60), ('-5', 1),
                                (format_datetime(datetime.fromtimestamp(now + 120, timezone.utc)), 119)]:
            result = _retry_delay(HTTPError('https://example.org', 503, 'unavailable', {'Retry-After': value}, None), now)
            self.assertGreaterEqual(result, expected)
            self.assertLessEqual(result, expected + 1)
        self.assertEqual(_retry_delay(HTTPError('https://example.org', 429, 'limited', {'retry-after': '120'}, None), now), 120)
        self.assertIsNone(_retry_delay(HTTPError('https://example.org', 403, 'forbidden', {'Retry-After': '120'}, None), now))
        self.assertIsNone(_retry_delay(HTTPError('https://example.org', 503, 'unavailable', {}, None), now))
        self.assertEqual(_retry_delay(HTTPError('https://example.org', 429, 'limited', {}, None), now), 60)


class HttpControlSqliteTest(HttpControlAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class HttpControlPostgresTest(HttpControlAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_concurrent_first_reservations_have_one_owner(self):
        controls = [PublisherRequests(self.repo, self.job(str(index))) for index in range(6)]
        gate = Barrier(6)
        def reserve(control):
            gate.wait(timeout=10)
            try:
                control.reserve('https://publisher.example.org/one')
                return True
            except HostBackpressure:
                return False
        try:
            with ThreadPoolExecutor(max_workers=6) as pool:
                self.assertEqual(sum(pool.map(reserve, controls)), 1)
        finally:
            for control in controls:
                control.release()
