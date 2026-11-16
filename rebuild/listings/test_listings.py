"""Complete-page protocol and real PostgreSQL interrupted-run regressions."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
import unittest
from uuid import uuid4

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
from sync import connect
from rebuild.institutions.source import canonical, digest
from rebuild.listings.protocol import parse, DOM
from rebuild.listings.store import open_scan, snapshot, commit_page, StalePage
from rebuild.listings.runner import run
from rebuild.listings.window import daily_inputs


def fixture(ids, terminal=False):
    return canonical({'items': [{'id': item, 'title': 'Official ' + item} for item in ids],
                      'complete': True, 'terminal': terminal})


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.inputs = {'adapter': 'fixture-v1', 'revision': 1,
                       'pages': ['https://example.org/1', 'https://example.org/2']}

    def test_partial_malformed_duplicate_and_nonterminal_empty(self):
        for raw in (b'{}', b'{', b'{"items":[],"items":[],"complete":true,"terminal":true}',
                    fixture(['a', 'a']), fixture([]), b'{"items":[],"complete":false,"terminal":false}'):
            with self.subTest(raw=raw), self.assertRaises((ValueError, UnicodeError)):
                parse(raw, self.inputs, 0)

    def test_terminal_and_every_item_validated(self):
        self.assertEqual(parse(fixture([], True), self.inputs, 1), ([], True))
        value = {'items': [{'id': 'a'}, {'id': None}], 'complete': True, 'terminal': False}
        with self.assertRaises(ValueError):
            parse(canonical(value), self.inputs, 0)

    def test_retained_dom_bodies_reparsed_not_cached_acceptance(self):
        root = Path(__file__).resolve().parents[2]
        evidence = root / 'docs/verification/dentro-rebuild/evidence/c22-shared-municipal-publisher'
        inputs = {'adapter': 'dom-date-v1', 'revision': 1, 'pages': [DOM + '2026-11-10']}
        raw = (evidence / 'edition-7803-date-lookup.json').read_bytes()
        items, terminal = parse(raw, inputs, 0)
        self.assertEqual([identity for identity, _ in items], ['7803'])
        self.assertTrue(terminal)
        with self.assertRaises(ValueError):
            parse(raw, dict(inputs, pages=[DOM + '2026-11-13']), 0)
        self.assertEqual(parse(b'{"success":true,"data":[]}', inputs, 0), ([], True))
        bounded = dict(inputs, pages=[DOM + '2026-11-10', DOM + '2026-11-11'])
        self.assertEqual(parse(b'{"success":true,"data":[]}', bounded, 0), ([], False))
        for raw in (b'{"success":false,"data":[]}', b'{"success":true}', b'{"success":true,"data":[{}]}'):
            with self.assertRaises(ValueError):
                parse(raw, inputs, 0)


class WindowTests(unittest.TestCase):
    def test_bounds_overlap_and_invalid_configuration(self):
        options = dict(observation='check-1', day='2026-11-11', earliest='2026-01-01',
                       latest='2026-11-11', lookback_days=3, url_template='https://example.org/{date}',
                       adapter='fixture-v1')
        inputs = daily_inputs(**options)
        self.assertEqual(inputs['pages'], ['https://example.org/2026-11-09',
                                          'https://example.org/2026-11-10', 'https://example.org/2026-11-11'])
        clipped = daily_inputs(**dict(options, earliest='2026-11-10'))
        self.assertEqual(len(clipped['pages']), 2)
        for change in ({'lookback_days': 0}, {'lookback_days': 367}, {'lookback_days': True},
                       {'day': '2026-02-30'}, {'latest': '2026-11-12'}, {'earliest': '2026-11-12'},
                       {'latest': '2026-11-01'}, {'observation': ''}, {'url_template': 'https://example.org/'},
                       {'day': None}, {'earliest': '20261101'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                daily_inputs(**dict(options, **change))
        inputs['pages'].reverse()
        with self.assertRaises(ValueError):
            parse(fixture(['a']), inputs, 0)


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.connection = connect()
        self.key = 'c31-test-' + uuid4().hex
        self.inputs = {'adapter': 'fixture-v1', 'revision': 1,
                       'pages': ['https://example.org/1', 'https://example.org/2', 'https://example.org/3']}
        self.scans = []

    def tearDown(self):
        # Only test-owned scans are removed; existing source evidence is untouched.
        for scan in self.scans:
            with self.connection.transaction():
                self.connection.execute('DELETE FROM public.dentro_iaia_listing_edition_version WHERE first_scan_id=%s', (scan,))
                for table in ('item', 'page', 'scan'):
                    self.connection.execute(f'DELETE FROM public.dentro_iaia_listing_{table} WHERE scan_id=%s', (scan,))
        self.connection.close()

    def open(self, inputs=None, source=None):
        scan = open_scan(self.connection, source or self.key, 'listing', self.inputs if inputs is None else inputs)
        if scan not in self.scans:
            self.scans.append(scan)
        return scan

    def test_interrupted_resume_counts_hashes_and_lost_ack(self):
        scan = self.open()
        bodies = [fixture(['a', 'b']), fixture(['c']), fixture([], True)]
        calls = []
        def fetcher(inputs, page, deadline):
            self.assertEqual(self.connection.info.transaction_status.name, 'IDLE')
            calls.append(page)
            if page == 1 and len(calls) == 2:
                raise OSError('simulated interruption before page commit')
            return bodies[page]
        with self.assertRaises(OSError):
            run(self.connection, self.key, 'listing', self.inputs, fetcher=fetcher)
        self.assertEqual(snapshot(self.connection, scan)[1:], (1, False))
        # Simulate process restart through a separate authenticated connection.
        with connect() as resumed:
            result = run(resumed, self.key, 'listing', self.inputs, fetcher=fetcher)
        self.assertEqual((result['next_page'], result['terminal']), (3, True))
        self.assertEqual(calls, [0, 1, 1, 2])
        self.assertTrue(commit_page(self.connection, scan, 0, bodies[0])['replayed'])
        rows = self.connection.execute('''SELECT page_number,body_digest,item_count FROM public.dentro_iaia_listing_page
            WHERE scan_id=%s ORDER BY page_number''', (scan,)).fetchall()
        self.assertEqual(rows, [(i, digest(body), count) for i, (body, count) in enumerate(zip(bodies, [2, 1, 0]))])
        items = self.connection.execute('''SELECT native_id,item FROM public.dentro_iaia_listing_item
            WHERE scan_id=%s ORDER BY page_number,ordinal''', (scan,)).fetchall()
        self.assertEqual([row[0] for row in items], ['a', 'b', 'c'])
        self.assertEqual(digest(canonical(items)), digest(canonical([(x, {'id': x, 'title': 'Official ' + x}) for x in ['a','b','c']])))
        self.assertEqual(run(self.connection, self.key, 'listing', self.inputs, fetcher=fetcher)['pages'], [])

    def test_late_item_sql_failure_rolls_back_page_and_cursor(self):
        scan = self.open()
        commit_page(self.connection, scan, 0, fixture(['a']))
        with self.assertRaises(psycopg.errors.UniqueViolation):
            commit_page(self.connection, scan, 1, fixture(['b', 'a']))
        self.assertEqual(snapshot(self.connection, scan)[1:], (1, False))
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_listing_page WHERE scan_id=%s', (scan,)).fetchone()[0], 1)
        self.assertEqual(self.connection.execute('SELECT count(*) FROM public.dentro_iaia_listing_item WHERE scan_id=%s', (scan,)).fetchone()[0], 1)
        versions = self.connection.execute('''SELECT native_id FROM public.dentro_iaia_listing_edition_version
            WHERE source_key=%s''', (self.key,)).fetchall()
        self.assertEqual(versions, [('a',)])
        commit_page(self.connection, scan, 1, fixture(['b']))

    def test_concurrent_workers_fenced_without_network_lock(self):
        scan = self.open()
        barrier = threading.Barrier(2)
        def worker(identity):
            with connect() as connection:
                self.assertEqual(snapshot(connection, scan)[1], 0)
                barrier.wait(timeout=5)
                try:
                    return commit_page(connection, scan, 0, fixture([identity]))
                except StalePage:
                    return 'stale'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, ['one', 'two']))
        self.assertEqual(results.count('stale'), 1)
        self.assertEqual(snapshot(self.connection, scan)[1:], (1, False))
        with self.assertRaises(StalePage):
            commit_page(self.connection, scan, 0, fixture(['third']))
        with self.assertRaises(StalePage):
            commit_page(self.connection, scan, 2, fixture([], True))

    def test_overlapping_observations_late_extra_restart_and_unchanged(self):
        def inputs(key, day):
            return daily_inputs(observation=key, day=day, earliest='2026-01-01', latest=day,
                                lookback_days=3, url_template=DOM + '{date}', adapter='dom-date-v1')
        first = inputs('daily-10', '2026-11-10')
        second = inputs('daily-11', '2026-11-11')
        original = {'id': 100, 'dt_publicacao': '2026-11-09', 'title': 'Original'}
        extra = {'id': 101, 'dt_publicacao': '2026-11-09', 'title': 'Extra'}
        editions = [original]
        calls = []
        def fetcher(stored, page, deadline):
            calls.append(stored['pages'][page])
            day = stored['pages'][page][len(DOM):]
            return canonical({'success': True, 'data': [item for item in editions if item['dt_publicacao'] == day]})
        first_scan = self.open(first)
        result = run(self.connection, self.key, 'listing', first, fetcher=fetcher)
        self.assertEqual(sum(page['new_versions'] for page in result['pages']), 1)
        editions.append(extra)  # Published for a prior date after its earlier observation completed.
        second_scan = self.open(second)
        def interrupted(stored, page, deadline):
            if page == 1:
                raise OSError('interrupted overlapping date scan')
            return fetcher(stored, page, deadline)
        with self.assertRaises(OSError):
            run(self.connection, self.key, 'listing', second, fetcher=interrupted)
        self.assertEqual(snapshot(self.connection, second_scan)[1:], (1, False))
        raw = fetcher(second, 0, 0)
        replay = commit_page(self.connection, second_scan, 0, raw)
        self.assertEqual((replay['replayed'], replay['new_versions']), (True, 0))
        with connect() as restarted:
            resumed = run(restarted, self.key, 'listing', second, fetcher=fetcher)
        self.assertEqual((resumed['next_page'], resumed['terminal']), (3, True))
        third = dict(second, observation=dict(second['observation'], key='fresh-check-same-window'))
        third_scan = self.open(third)
        unchanged = run(self.connection, self.key, 'listing', third, fetcher=fetcher)
        self.assertEqual(sum(page['new_versions'] for page in unchanged['pages']), 0)
        self.assertEqual(len({first_scan, second_scan, third_scan}), 3)
        versions = self.connection.execute("""SELECT native_id,item FROM public.dentro_iaia_listing_edition_version
            WHERE source_key=%s ORDER BY native_id""", (self.key,)).fetchall()
        self.assertEqual(versions, [('100', original), ('101', extra)])
        bodies = self.connection.execute("""SELECT raw_body,body_digest FROM public.dentro_iaia_listing_page
            WHERE scan_id=%s ORDER BY page_number""", (third_scan,)).fetchall()
        self.assertEqual(len(bodies), 3)
        self.assertTrue(all(digest(bytes(body)) == body_hash for body, body_hash in bodies))

    def test_changed_metadata_retains_versions_and_source_isolation(self):
        inputs = dict(self.inputs, pages=['https://example.org/one'])
        first = self.open(inputs)
        old = fixture(['same'], True)
        self.assertEqual(commit_page(self.connection, first, 0, old)['new_versions'], 1)
        changed_inputs = dict(inputs, revision=2)
        second = self.open(changed_inputs)
        changed = canonical({'items': [{'id': 'same', 'title': 'Corrected metadata'}],
                             'complete': True, 'terminal': True})
        self.assertEqual(commit_page(self.connection, second, 0, changed)['new_versions'], 1)
        # Reappearance of old bytes is already known and cannot erase the correction.
        third = self.open(dict(inputs, revision=3))
        self.assertEqual(commit_page(self.connection, third, 0, old)['new_versions'], 0)
        other = self.open(inputs, source=self.key + '-other')
        self.assertEqual(commit_page(self.connection, other, 0, old)['new_versions'], 1)
        rows = self.connection.execute("""SELECT item FROM public.dentro_iaia_listing_edition_version
            WHERE source_key=%s AND native_id='same' ORDER BY item->>'title' """, (self.key,)).fetchall()
        self.assertEqual([row[0]['title'] for row in rows], ['Corrected metadata', 'Official same'])

    def test_source_and_revision_independent_and_broken_page_unresolved(self):
        first = self.open()
        second = self.open(source=self.key + '-other')
        third = self.open(inputs=dict(self.inputs, revision=2))
        self.assertEqual(len({first, second, third}), 3)
        for invalid in (b'{}', fixture([]), fixture(['ok', 'ok'])):
            with self.assertRaises(ValueError):
                commit_page(self.connection, first, 0, invalid)
        self.assertEqual(snapshot(self.connection, first)[1:], (0, False))
        commit_page(self.connection, first, 0, fixture(['one']))
        self.assertEqual(snapshot(self.connection, second)[1:], (0, False))
        self.assertEqual(snapshot(self.connection, third)[1:], (0, False))


if __name__ == '__main__':
    unittest.main()
