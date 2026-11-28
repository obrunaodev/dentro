"""Regress date planning, scoped evidence and exact PostgreSQL resume."""
from datetime import date
import os
import socket
from pathlib import Path
import tempfile
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from rebuild.listings.date_range import _tasks, run
from rebuild.transport.http import PublicHTTPS
from rebuild.transport.http import AlternateAddressTimeout, Response, SourceFailure
from rebuild.listings.range_http import OfficialFetch
from rebuild.listings.range_retry_pages import RetryPages
from rebuild.institutions.sync import connect


ROOT = 'https://public.example.org/'
PROFILE = {'adapter': 'dom', 'hosts': ['public.example.org', 'api.example.org'],
           'bearer_hosts': ['api.example.org'], 'token_paths': ['/token']}
GOVERNMENT = {'id': 'example-gazette', 'kind': 'publication_directory', 'scope': 'test', 'branch': 'publisher'}
WINDOW = date(2026, 8, 3), date(2026, 8, 4)


class RangeHTTPTests(TestCase):
    def test_alternate_is_used_once_only_for_public_read_timeouts(self):
        outcomes = [AlternateAddressTimeout('transport_TimeoutError'), Response(ROOT, b'root', 200, {}),
                    AlternateAddressTimeout('transport_TimeoutError'), AlternateAddressTimeout('transport_TimeoutError'),
                    Response(ROOT + 'denied', b'', 403, {})]
        def network(*args, **kwargs):
            outcome = outcomes.pop(0)
            if isinstance(outcome, ValueError):
                raise outcome
            return outcome
        with tempfile.TemporaryDirectory() as folder:
            fetch = OfficialFetch(ROOT, PROFILE, Path(folder), time.monotonic()+10, cache=RetryPages(), network=network)
            self.assertEqual(fetch(ROOT).raw, b'root')
            with self.assertRaisesRegex(SourceFailure, 'transport_TimeoutError'):
                fetch(ROOT + 'slow', parent=ROOT)
            with self.assertRaisesRegex(SourceFailure, 'http_403'):
                fetch(ROOT + 'denied', parent=ROOT)
            self.assertEqual([r['status'] for r in fetch.receipts], [None, 200, None, None, 403])

    def test_endpoint_selection_checks_all_dns_answers_before_connecting(self):
        host = 'public.example.org'
        def resolved(ip):
            return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', (ip, 443))
        conn = PublicHTTPS(host, address_penalties={(host, '1.1.1.1'): 1})
        with patch('socket.getaddrinfo', return_value=[resolved('1.1.1.1'), resolved('8.8.8.8')]), \
                patch('socket.create_connection', side_effect=TimeoutError) as dial:
            with self.assertRaises(TimeoutError):
                conn.connect()
            self.assertEqual(dial.call_args.args[0], ('8.8.8.8', 443))
            self.assertTrue(conn.alternative)
        with patch('socket.getaddrinfo', return_value=[resolved('8.8.8.8'), resolved('127.0.0.1')]), \
                patch('socket.create_connection') as dial:
            with self.assertRaisesRegex(ValueError, 'Nonpublic'):
                conn.connect()
            dial.assert_not_called()

    def test_retry_requires_same_parent_verified_body_and_public_get(self):
        calls = []
        def transport(url, method, body, headers, limit, deadline):
            calls.append(url)
            return Response(url, url.encode(), 200, {'content-type': 'text/html', 'set-cookie': 'private'})

        with tempfile.TemporaryDirectory() as folder:
            def start(saved=()):
                return OfficialFetch(ROOT, PROFILE, Path(folder), time.monotonic() + 10,
                                     cache=RetryPages(saved), network=transport)
            first = start()
            child = ROOT + 'list'
            first(ROOT)
            first(child, parent=ROOT)
            first('https://api.example.org/private', parent=ROOT, headers={'authorization': 'Bearer private'})
            headers = first.receipts[1]['replay_headers']
            self.assertEqual(headers, {'content-type': 'text/html'})
            self.assertNotIn('replay_headers', first.receipts[2])
            retry = start(first.receipts)
            with self.assertRaisesRegex(SourceFailure, 'unverified_source_edge'):
                retry(child, parent=ROOT)
            retry(ROOT)
            retry(child, parent=ROOT)
            self.assertEqual(retry.receipts[1], dict(first.receipts[1], cached=True))
            self.assertEqual(len(calls), 3)
            (Path(folder) / first.receipts[1]['sha256']).write_bytes(b'changed')
            with self.assertRaisesRegex(SourceFailure, 'retained_retry_page_changed'):
                retry(child, parent=ROOT)
            (Path(folder) / first.receipts[1]['sha256']).unlink()
            missing = start(first.receipts)
            missing(ROOT)
            missing(child, parent=ROOT)
            self.assertEqual(calls[-1], child)

    def test_mismatching_or_old_captures_cannot_resume_another_walk(self):
        with tempfile.TemporaryDirectory() as folder:
            first = OfficialFetch(ROOT, PROFILE, Path(folder), time.monotonic() + 5, cache=RetryPages(),
                network=lambda *args: Response(ROOT, b'root', 200, {}))
            first(ROOT)
            receipt, = first.receipts
            self.assertFalse(RetryPages([dict(receipt, retrieved_at='2001-01-01T00:00:00+00:00')]).captures)
            key = (ROOT, None)
            self.assertIsNone(RetryPages([receipt, dict(receipt, sha256='e'*64)]).captures[key])

    def test_pending_http_200_is_refetched_and_changed_parent_refreshes_children(self):
        states = iter([b'root', b'in preparation', b'initial', b'published', b'final PDF'])
        def transport(url, *_):
            return Response(url, next(states), 200, {})
        with tempfile.TemporaryDirectory() as folder:
            listing, document = ROOT + 'calendar', ROOT + 'doc'
            original = OfficialFetch(ROOT, PROFILE, Path(folder), time.monotonic()+5, cache=RetryPages(), network=transport)
            original(ROOT)
            original(listing, parent=ROOT)
            original(document, parent=listing)
            gaps = [{'url': listing, 'reason': 'edition_in_preparation'}]
            cache = RetryPages(original.receipts, gaps)
            retry = OfficialFetch(ROOT, PROFILE, Path(folder), time.monotonic()+5, cache=cache, network=transport)
            retry(ROOT)
            self.assertTrue(retry.receipts[-1]['cached'])
            self.assertEqual(retry(listing, parent=ROOT).raw, b'published')
            self.assertEqual(retry(document, parent=listing).raw, b'final PDF')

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
    def test_daily_portal_resumes_at_next_date_with_same_root_identity(self):
        profile = {'adapter': 'portal', 'supplements': [{'camara_journal_supplements': True}]}
        roots = [(GOVERNMENT, ROOT, profile)]
        calls = []

        def reader(task, *_):
            calls.append((task[0]['id'], task[-1]))
            return {'state': 'checked'}

        with connect() as connection, tempfile.TemporaryDirectory() as folder:
            args = connection, roots, WINDOW, 'fixture-' + uuid4().hex, Path(folder)
            options = {'max_tasks': 1, 'seconds': 10, 'observer': reader}
            first = run(*args, **options)
            second = run(*args, **options)
            self.assertEqual(first['run_id'], second['run_id'])
            self.assertEqual(first['states'], {'checked': 1, 'pending': 1})
            self.assertEqual(second['states'], {'checked': 2})
            self.assertEqual(calls, [(GOVERNMENT['id'], day) for day in WINDOW])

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
