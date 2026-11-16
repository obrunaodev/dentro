"""Synthetic route moves at the HTTP boundary, with isolated real PostgreSQL rows."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import threading
import sys
import unittest
from uuid import uuid4
import psycopg
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
from rebuild.institutions.sync import connect
from rebuild.institutions.source import canonical, digest
from rebuild.listings.protocol import parse
from rebuild.listings.route_proof import verify
from rebuild.listings.routes import register, current, recover, revoke
from rebuild.listings.runner import run
from rebuild.listings.store import open_scan, commit_page, StalePage


POLICY = {'authority_url': 'https://authority.example.org/official', 'scope': 'Example municipal acts',
          'link_text': 'Example municipal acts listing', 'effective_from': '2026-01-01',
          'effective_until': '2026-12-31', 'adapter': 'date-json-v1'}
OLD = {'adapter': 'date-json-v1', 'revision': 1, 'date_template': 'https://old.example.org/date/{date}',
       'pages': ['https://old.example.org/date/2026-11-10']}
NEW = {'adapter': 'date-json-v1', 'revision': 2, 'date_template': 'https://new.example.org/edition?date={date}',
       'pages': ['https://new.example.org/edition?date=2026-11-10']}
BODY = canonical({'success': True, 'data': [{'id': 31, 'dt_publicacao': '2026-11-10', 'title': 'Original'}]})
AUTHORITY = ('<a href="' + NEW['pages'][0] + '">Example municipal acts listing</a>').encode()


def network(url, deadline):
    return {POLICY['authority_url']: AUTHORITY, NEW['pages'][0]: BODY}[url]


class InterruptedUpdate(psycopg.Connection):
    def execute(self, *args, **kwargs):
        cursor = super().execute(*args, **kwargs)
        if str(args[0]).lstrip().startswith('UPDATE public.dentro_iaia_listing_route'):
            raise ConnectionError('synthetic crash after SQL update before commit')
        return cursor


class ProofTests(unittest.TestCase):
    def test_explicit_link_and_complete_reader_are_both_required(self):
        evidence = verify(POLICY, NEW, '2026-11-16', fetcher=network)
        self.assertEqual(bytes.fromhex(evidence['pages'][0]['raw']), BODY)
        for authority in (b'<a href="https://new.example.org/">Example municipal acts listing</a>',
                          AUTHORITY.replace(b'Example municipal', b'Other municipal'), b'{}'):
            with self.subTest(authority=authority), self.assertRaises(ValueError):
                verify(POLICY, NEW, '2026-11-16', fetcher=lambda url, deadline: authority)
        for raw in (b'{}', b'{', b'{"success":true,"data":[{"id":31}]}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                verify(POLICY, NEW, '2026-11-16', fetcher=lambda url, deadline: AUTHORITY if url == POLICY['authority_url'] else raw)
        with self.assertRaises(ValueError):
            verify(POLICY, NEW, '2027-01-01', fetcher=network)

    def test_unverified_private_and_unsupported_routes(self):
        for change in ({'pages': ['https://127.0.0.1/private']}, {'pages': ['http://new.example.org/date']},
                       {'adapter': 'accepted-json'}, {'date_template': 'https://new.example.org/{date}/{date}'},
                       {'pages': ['https://new.example.org/edition?date=2026-11-11']}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(POLICY, dict(NEW, **change), '2026-11-16', fetcher=network)
        other = dict(POLICY, scope='Other scope', link_text='Other scope listing')
        with self.assertRaises(ValueError):
            verify(other, NEW, '2026-11-16', fetcher=network)


class RouteDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.connection = connect()
        self.source = 'c33-test-' + uuid4().hex
        self.other = self.source + '-other'
        for source in (self.source, self.other):
            register(self.connection, source, 'listing', POLICY, OLD)

    def tearDown(self):
        with self.connection.transaction():
            for source in (self.source, self.other):
                self.connection.execute('DELETE FROM public.dentro_iaia_listing_edition_version WHERE source_key=%s', (source,))
                for table in ('item', 'page'):
                    self.connection.execute(f'''DELETE FROM public.dentro_iaia_listing_{table} WHERE scan_id IN
                        (SELECT scan_id FROM public.dentro_iaia_listing_scan WHERE source_key=%s)''', (source,))
                self.connection.execute('DELETE FROM public.dentro_iaia_listing_scan WHERE source_key=%s', (source,))
                self.connection.execute('DELETE FROM public.dentro_iaia_listing_route WHERE source_key=%s', (source,))
        self.connection.close()

    def move(self, **options):
        return recover(self.connection, self.source, 'listing', 1, NEW, '2026-11-16', fetcher=network, **options)

    def test_move_retains_alias_and_deduplicates_editions_with_normal_runner(self):
        old = run(self.connection, self.source, 'listing', OLD, route_generation=1, fetcher=lambda *args: BODY)
        self.assertEqual(old['pages'][0]['new_versions'], 1)
        self.assertEqual(self.move(), 2)
        new = run(self.connection, self.source, 'listing', NEW, route_generation=2, fetcher=lambda *args: BODY)
        self.assertEqual(new['pages'][0]['new_versions'], 0)
        self.assertEqual(self.move(), 2)
        self.assertEqual(run(self.connection, self.source, 'listing', NEW, route_generation=2)['pages'], [])
        with self.connection.transaction():
            history = self.connection.execute('SELECT history FROM public.dentro_iaia_listing_route WHERE source_key=%s', (self.source,)).fetchone()[0]
            urls = self.connection.execute('''SELECT source_url FROM public.dentro_iaia_listing_page p JOIN
                public.dentro_iaia_listing_scan s USING(scan_id) WHERE s.source_key=%s ORDER BY source_url''', (self.source,)).fetchall()
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]['inputs'], OLD)
        with self.connection.transaction():
            raw = self.connection.execute('''SELECT raw_body FROM public.dentro_iaia_institution_document
                WHERE document_digest=%s''', (history[1]['evidence']['authority_sha256'],)).fetchone()[0]
        self.assertEqual(bytes(raw), AUTHORITY)
        self.assertEqual({row[0] for row in urls}, {OLD['pages'][0], NEW['pages'][0]})
        self.assertEqual(current(self.connection, self.other, 'listing')[0], 1)
        fresh = run(self.connection, self.source, 'listing', dict(NEW, revision=3),
                    route_generation=2, fetcher=lambda *args: BODY)
        self.assertNotEqual(new['scan_id'], fresh['scan_id'])
        self.assertEqual(fresh['pages'][0]['new_versions'], 0)
        with self.connection.transaction():
            count = self.connection.execute('''SELECT count(*) FROM public.dentro_iaia_listing_edition_version
                WHERE source_key=%s''', (self.source,)).fetchone()[0]
        self.assertEqual(count, 1)

    def test_failure_and_transaction_rollback_leave_original_active(self):
        def crash(url, deadline):
            if url == POLICY['authority_url']:
                return AUTHORITY
            raise ConnectionError('synthetic interrupted replacement fetch')
        with self.assertRaises(ConnectionError):
            recover(self.connection, self.source, 'listing', 1, NEW, '2026-11-16', fetcher=crash)
        self.assertEqual(current(self.connection, self.source, 'listing')[::2], (1, OLD))
        with InterruptedUpdate.connect(os.environ['DATABASE_DSN'], autocommit=True,
                password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip()) as interrupted:
            unique_authority = AUTHORITY + ('<!--' + uuid4().hex + '-->').encode()
            def rollback_network(url, deadline):
                return unique_authority if url == POLICY['authority_url'] else BODY
            with self.assertRaises(ConnectionError):
                recover(interrupted, self.source, 'listing', 1, NEW, '2026-11-16', fetcher=rollback_network)
        with self.connection.transaction():
            self.assertIsNone(self.connection.execute('''SELECT document_digest FROM public.dentro_iaia_institution_document
                WHERE document_digest=%s''', (digest(unique_authority),)).fetchone())
        self.assertEqual(current(self.connection, self.source, 'listing')[::2], (1, OLD))
        self.assertEqual(self.move(), 2)

    def test_revoke_fences_old_scan_replay_and_unbound_bypass(self):
        scan = open_scan(self.connection, self.source, 'listing', OLD, route_generation=1)
        self.move()
        for action in (lambda: commit_page(self.connection, scan, 0, BODY),
                       lambda: open_scan(self.connection, self.source, 'listing', NEW)):
            with self.assertRaises(StalePage):
                action()
        revoke(self.connection, self.source, 'listing', 2, 'synthetic revocation')
        with self.assertRaises(ValueError):
            self.move()
        self.assertEqual(current(self.connection, self.source, 'listing')[::2], (3, None))

    def test_proposal_finishing_after_revoke_cannot_roll_it_back(self):
        fetched, resume = threading.Event(), threading.Event()
        def delayed(url, deadline):
            if url == NEW['pages'][0]:
                fetched.set()
                self.assertTrue(resume.wait(10))
            return network(url, deadline)
        def worker():
            with connect() as connection:
                return recover(connection, self.source, 'listing', 1, NEW, '2026-11-16', fetcher=delayed)
        with ThreadPoolExecutor(max_workers=1) as pool:
            proposal = pool.submit(worker)
            self.assertTrue(fetched.wait(10))
            revoke(self.connection, self.source, 'listing', 1, 'concurrent revoke')
            resume.set()
            with self.assertRaises(ValueError):
                proposal.result(timeout=10)
        self.assertEqual(current(self.connection, self.source, 'listing')[::2], (2, None))


if __name__ == '__main__':
    unittest.main()
