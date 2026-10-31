import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import Mock

from app.coverage_cache import CollectionCoverageCache


class RepositoryIO:
    def __init__(self, publications=1):
        self.collection_coverage = Mock(return_value={'unique_publications': publications,
                                                     'sources': [{'source_id': 'dou', 'unique_documents': 3}]})
        self.source_status = Mock(return_value=[{'source_id': 'dou', 'last_attempt': {'status': 'success'}}])


class CollectionCoverageCacheTest(unittest.TestCase):
    def test_concurrent_requests_share_one_coverage_and_status_scan(self):
        repo, cache = RepositoryIO(), CollectionCoverageCache()
        entered, release, ready = Event(), Event(), Barrier(9)
        result = repo.collection_coverage.return_value

        def coverage_scan():
            entered.set()
            self.assertTrue(release.wait(3))
            return result

        def read_after_barrier():
            ready.wait(3)
            return cache.read(repo)

        repo.collection_coverage.side_effect = coverage_scan
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(read_after_barrier) for _ in range(8)]
            ready.wait(3)
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(repo.collection_coverage.call_count, 1)
                self.assertTrue(all(not future.done() for future in futures))
            finally:
                release.set()
            values = [future.result(timeout=3) for future in futures]
        self.assertTrue(all(value == values[0] for value in values))
        self.assertEqual(repo.collection_coverage.call_count, 1)
        self.assertEqual(repo.source_status.call_count, 1)
        self.assertEqual(len({id(value[0]) for value in values}), 8)

    def test_each_repository_keeps_its_own_cached_result(self):
        cache = CollectionCoverageCache()
        first, second = RepositoryIO(1), RepositoryIO(7)
        self.assertEqual(cache.read(first)[0]['unique_publications'], 1)
        self.assertEqual(cache.read(second)[0]['unique_publications'], 7)
        self.assertEqual(cache.read(first)[0]['unique_publications'], 1)
        self.assertEqual(first.collection_coverage.call_count, 1)
        self.assertEqual(second.collection_coverage.call_count, 1)

    def test_expiry_refreshes_both_scans_after_sixty_seconds(self):
        now = [0.0]
        repo, cache = RepositoryIO(), CollectionCoverageCache(clock=lambda: now[0])
        cache.read(repo)
        now[0] = 59.9
        cache.read(repo)
        self.assertEqual(repo.collection_coverage.call_count, 1)
        now[0] = 60.0
        cache.read(repo)
        self.assertEqual(repo.collection_coverage.call_count, 2)
        self.assertEqual(repo.source_status.call_count, 2)

    def test_callers_and_repository_cannot_mutate_cached_data(self):
        repo, cache = RepositoryIO(), CollectionCoverageCache()
        coverage, statuses = cache.read(repo)
        coverage['sources'][0]['unique_documents'] = 999
        statuses[0]['last_attempt']['status'] = 'failed'
        repo.collection_coverage.return_value['sources'][0]['unique_documents'] = 888
        repo.source_status.return_value[0]['last_attempt']['status'] = 'partial'
        coverage, statuses = cache.read(repo)
        self.assertEqual(coverage['sources'][0]['unique_documents'], 3)
        self.assertEqual(statuses[0]['last_attempt']['status'], 'success')

    def test_failed_coverage_or_status_reads_are_retried_without_partial_cache(self):
        for failing_method in ('collection_coverage', 'source_status'):
            with self.subTest(failing_method=failing_method):
                repo, cache = RepositoryIO(), CollectionCoverageCache()
                failure = getattr(repo, failing_method)
                failure.side_effect = OSError('Database read interrupted')
                with self.assertRaises(OSError):
                    cache.read(repo)
                failure.side_effect = None
                self.assertEqual(cache.read(repo)[0]['unique_publications'], 1)
                cache.read(repo)
                self.assertEqual(repo.collection_coverage.call_count, 2)
                self.assertEqual(repo.source_status.call_count, 2 if failing_method == 'source_status' else 1)

    def test_scan_duration_does_not_consume_the_freshness_window(self):
        now = [0.0]
        repo, cache = RepositoryIO(), CollectionCoverageCache(clock=lambda: now[0])

        def slow_scan():
            now[0] += 20
            return {'unique_publications': 1}

        repo.collection_coverage.side_effect = slow_scan
        cache.read(repo)
        now[0] = 79
        cache.read(repo)
        self.assertEqual(repo.collection_coverage.call_count, 1)
        now[0] = 80
        cache.read(repo)
        self.assertEqual(repo.collection_coverage.call_count, 2)
