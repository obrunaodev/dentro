"""Regress date planning, scoped evidence and exact PostgreSQL resume."""
from datetime import date
import os
from pathlib import Path
import tempfile
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from rebuild.listings.date_range import _tasks, run
from rebuild.listings.range_http import OfficialFetch, Response, SourceFailure
from rebuild.listings.runner import connect


ROOT = 'https://public.example.org/'
PROFILE = {'adapter': 'dom', 'hosts': ['public.example.org', 'api.example.org'],
           'bearer_hosts': ['api.example.org'], 'token_paths': ['/token']}
GOVERNMENT = {'id': 'example-gazette', 'kind': 'publication_directory', 'scope': 'test', 'branch': 'publisher'}
WINDOW = date(2026, 8, 3), date(2026, 8, 4)


class RangeHTTPTests(TestCase):
    def test_unknown_parents_and_private_edge_never_reach_transport(self):
        with tempfile.TemporaryDirectory() as folder:
            def network(*args):
                raise AssertionError('Unverified edge reached the network')
            fetch = OfficialFetch(ROOT, PROFILE, Path(folder), time.monotonic() + 5, network=network)
            with self.assertRaisesRegex(SourceFailure, 'unverified_source_edge'):
                fetch('https://api.example.org/records', parent='https://public.example.org/invented')
            with self.assertRaisesRegex(SourceFailure, 'unverified_source_edge'):
                fetch('https://foreign.example.org/records', parent=ROOT)

    def test_auth_response_and_header_never_enter_retained_evidence(self):
        token_url, listing = 'https://api.example.org/token', 'https://api.example.org/public'
        replies = {ROOT: b'official root', token_url: b'private anonymous bearer', listing: b'public listing'}
        calls = []
        with tempfile.TemporaryDirectory() as folder:
            def network(url, method, body, headers, limit, deadline):
                calls.append(url)
                return Response(url, replies[url], 200, {'content-type': 'application/json'})
            directory = Path(folder)
            fetch = OfficialFetch(ROOT, PROFILE, directory, time.monotonic() + 5, network=network)
            fetch(ROOT)
            fetch(token_url, parent=ROOT, method='POST', body=b'{}')
            secret = 'Bearer this is an anonymous secret'
            fetch(listing, parent=ROOT, headers={'Authorization': secret})
            self.assertEqual(fetch.acquired(listing).raw, replies[listing])
            self.assertEqual(calls, [ROOT, token_url, listing])
            self.assertNotIn(secret, repr(fetch.receipts))
            self.assertIsNone(fetch.receipts[1]['sha256'])
            self.assertNotIn(replies[token_url], [path.read_bytes() for path in directory.iterdir()])
            with self.assertRaisesRegex(SourceFailure, 'unverified_bearer_destination'):
                fetch(ROOT, headers={'Authorization': secret})

    def test_slow_request_timeout_cannot_extend_outer_scope(self):
        calls = []

        def network(url, method, body, headers, limit, deadline, **options):
            calls.append((deadline, options))
            return Response(url, b'official body', 200, {'content-type': 'text/html'})

        with tempfile.TemporaryDirectory() as folder, patch('rebuild.listings.range_http.time.monotonic', return_value=100):
            fetch = OfficialFetch(ROOT, PROFILE, Path(folder), 140, network=network)
            fetch(ROOT)
            fetch(ROOT + 'listing', parent=ROOT, timeout=45)
            with self.assertRaisesRegex(SourceFailure, 'invalid_request_timeout'):
                fetch(ROOT + 'invalid', parent=ROOT, timeout=46)
        self.assertEqual(calls, [(120, {}), (140, {'idle_timeout': 45})])

    def test_date_range_schedules_every_publisher_day_and_one_portal_window(self):
        portal = {**GOVERNMENT, 'id': 'another-root'}
        rows = list(_tasks([(GOVERNMENT, ROOT, PROFILE), (portal, ROOT, {'adapter': 'portal'})], WINDOW))
        self.assertEqual([(row[0]['id'], row[-1]) for row in rows],
                         [(GOVERNMENT['id'], WINDOW[0]), (GOVERNMENT['id'], WINDOW[1]), (portal['id'], WINDOW[0])])
        with self.assertRaises(ValueError):
            list(_tasks([], WINDOW[::-1]))


@skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL candidate required')
class RangeCheckpointTests(TestCase):
    def test_retry_filter_keeps_other_root_checkpoints(self):
        second = {**GOVERNMENT, 'id': 'another-gazette'}
        roots = [(GOVERNMENT, ROOT, PROFILE), (second, ROOT, PROFILE)]
        calls = []

        def blocked(task, *_):
            calls.append(task[0]['id'])
            return {'state': 'blocked', 'gaps': [{'reason': 'transport_TimeoutError'}]}

        with connect() as connection, tempfile.TemporaryDirectory() as folder:
            window = (WINDOW[0], WINDOW[0])
            work = Path(folder)
            name = 'fixture-' + uuid4().hex
            options = {'max_tasks': 2, 'seconds': 10, 'observer': blocked}
            initial = run(connection, roots, window, name, work, **options)
            retry = run(connection, roots, window, name, work, retry_gaps=True,
                        retry_roots={GOVERNMENT['id']}, **options)
            self.assertEqual(retry['run_id'], initial['run_id'])
            self.assertEqual(retry['new_checkpoints'], 1)
            self.assertEqual(calls, [GOVERNMENT['id'], second['id'], GOVERNMENT['id']])

    def test_resume_and_one_gap_retry_preserve_other_checkpoints(self):
        calls = []
        roots = [(GOVERNMENT, ROOT, PROFILE)]
        observation = 'fixture-' + uuid4().hex

        def fixture(task, window, directory, cache, deadline):
            day = task[-1]
            calls.append(day)
            state = 'blocked' if day == WINDOW[0] and calls.count(day) == 1 else 'checked'
            return {'state': state, 'publications': [], 'requests': [], 'day': day.isoformat()}

        with connect() as connection, tempfile.TemporaryDirectory() as work:
            work = Path(work)
            def test_run(limit, **options):
                return run(connection, roots, WINDOW, observation, work, max_tasks=limit, seconds=10,
                           observer=fixture, **options)
            self.assertEqual(test_run(1)['states'], {'blocked': 1, 'pending': 1})
            self.assertEqual(test_run(2)['states'], {'blocked': 1, 'checked': 1})
            self.assertEqual(test_run(2, retry_gaps=True)['states'], {'checked': 2})
            self.assertEqual(test_run(2, retry_gaps=True)['new_checkpoints'], 0)
            self.assertEqual(calls, [WINDOW[0], WINDOW[1], WINDOW[0]])
            self.assertEqual(len((work / 'checkpoints.jsonl').read_text().splitlines()), 2)

    def test_blocked_retry_preserves_the_exact_partial_receipt(self):
        results = iter([{'state': 'partial', 'publications': ['verified body'], 'gaps': [{}]},
                        {'state': 'blocked', 'publications': [], 'gaps': [{'reason': 'timeout'}]}])
        with connect() as connection, tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            roots = [(GOVERNMENT, ROOT, PROFILE)]
            observation = 'fixture-' + uuid4().hex
            settings = {'max_tasks': 1, 'seconds': 10, 'observer': lambda *_: next(results)}
            run(connection, roots, (WINDOW[0], WINDOW[0]), observation, work, **settings)
            original_export = (work / 'checkpoints.jsonl').read_bytes()
            result = run(connection, roots, (WINDOW[0], WINDOW[0]), observation, work, retry_gaps=True, **settings)
            self.assertEqual(result['states'], {'partial': 1})
            self.assertEqual(result['failed_retries_with_preserved_evidence'][0]['gaps'], [{'reason': 'timeout'}])
            self.assertEqual((work / 'checkpoints.jsonl').read_bytes(), original_export)
