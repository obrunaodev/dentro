"""Directory pages remain bounded and scoped to the authenticated account."""
from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
import json
import os
import unittest
from unittest.mock import patch

from test_ingestion_inventory_ledger import InventoryLedgerAssertions
import test_ingestion_contracts as contracts


class InventoryPaginationAssertions:
    prepare_two_page = InventoryLedgerAssertions.prepare_two_page
    prepare_directory_handoff = InventoryLedgerAssertions.prepare_directory_handoff
    ready_directory = InventoryLedgerAssertions.ready_directory
    prepare = InventoryLedgerAssertions.prepare
    scan_two_page = InventoryLedgerAssertions.scan_two_page
    scope = InventoryLedgerAssertions.scope

    def test_continues_past_200_and_rejects_changed_snapshot(self):
        from app.ingestion_inventory_pagination import directory_inventory_page
        job, pages = self.prepare_two_page()
        root = pages[self.parent['url']]
        card = root[root.index(b'<article'):root.index(b'</article>') + len(b'</article>')]
        cards = [card]
        for index in range(1, 205):
            cards.append(card.replace(b'Instituto de Pesquisa', ('Institute %03d' % index).encode())
                         .replace(b'native-42', ('native-%03d' % index).encode())
                         .replace(b'/journal/court', ('/journal/%03d' % index).encode()))
        pages[self.parent['url']] = b'<main class="directory">' + b''.join(cards) + b'</main>'
        self.scan_two_page(job, pages)
        with self.repo.connection() as db:
            result = json.loads(db.execute("SELECT result FROM discovery_targets WHERE id='directory:typed'").fetchone()['result'])
        self.assertEqual(len(result['observed_institutions']), 205)
        first = directory_inventory_page(self.repo, self.scope(), 'directory:typed')
        self.assertEqual(len(first['institutions']), 200)
        self.assertTrue(first['next_cursor'])
        second = directory_inventory_page(self.repo, self.scope(), 'directory:typed', first['next_cursor'])
        self.assertEqual(len(second['institutions']), 5)
        self.assertIsNone(second['next_cursor'])
        self.assertFalse({item['record_key'] for item in first['institutions']} & {item['record_key'] for item in second['institutions']})
        with self.repo.connection() as db:
            result['sha256'] = 'f' * 64
            db.execute("UPDATE discovery_targets SET result=? WHERE id='directory:typed'", (json.dumps(result),))
        with self.assertRaisesRegex(ValueError, 'changed'):
            directory_inventory_page(self.repo, self.scope(), 'directory:typed', first['next_cursor'])

    def test_one_page_typed_reader_pages_by_record_key(self):
        from app.ingestion_inventory_pagination import directory_inventory_page
        from app.ingestion_listing import enumerate_listing
        from app.source_discovery import discover_target
        self.ready_directory()
        job = self.prepare_directory_handoff()
        discover_target(self.repo, 'directory:typed', job)
        body = json.dumps({'items': [{'id': 'row-' + str(i), 'title': 'Institution ' + str(i),
            'institution': 'Institution ' + str(i), 'institution_id': 'native-' + str(i),
            'url': 'https://institution-' + str(i) + '.example.org/', 'jurisdiction': 'state',
            'branch': 'executive', 'state': 'AA', 'municipality_id': None, 'publisher_role': 'institution'}
            for i in range(3)], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(enumerate_listing(self.repo, self.queue.claim(['ingestion_listing'])).outcome, 'idle')
        first = directory_inventory_page(self.repo, self.scope(), 'directory:typed', limit=2)
        second = directory_inventory_page(self.repo, self.scope(), 'directory:typed', first['next_cursor'], limit=2)
        self.assertEqual(len(first['institutions']) + len(second['institutions']), 3)
        self.assertIsNone(second['next_cursor'])
        self.assertFalse({item['record_key'] for item in first['institutions']} & {item['record_key'] for item in second['institutions']})
        with self.repo.connection() as db:
            db.execute('''INSERT INTO discovery_records(source_id,record_key,revision,kind,payload,outcome,budget,updated_at)
                SELECT source_id,'zzzz-new-record',1,kind,payload,outcome,budget,updated_at FROM discovery_records
                WHERE source_id='directory-records' LIMIT 1''')
        with self.assertRaisesRegex(ValueError, 'changed'):
            directory_inventory_page(self.repo, self.scope(), 'directory:typed', first['next_cursor'], limit=2)

    def test_verified_duplicate_has_same_key_across_pages(self):
        from app.ingestion_candidate_jobs import admit_candidate
        from app.ingestion_inventory_pagination import directory_inventory_page
        from app.ingestion_listing import enumerate_listing
        from app.source_discovery import discover_target
        self.ready_directory()
        job = self.prepare_directory_handoff()
        discover_target(self.repo, 'directory:typed', job)
        common = {'title': 'Institution One', 'institution': 'Institution One', 'institution_id': 'native-one',
                  'url': 'https://institution-one.example.org/', 'jurisdiction': 'state', 'branch': 'executive',
                  'state': 'AA', 'municipality_id': None, 'publisher_role': 'institution'}
        body = json.dumps({'items': [{**common, 'id': 'first'}, {**common, 'id': 'second'}], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            enumerate_listing(self.repo, self.queue.claim(['ingestion_listing']))
        while admission := self.queue.claim(['ingestion_admission']):
            self.assertEqual(admit_candidate(self.repo, admission).outcome, 'directory_approved')
        cursor, observed = None, []
        for _ in range(4):
            page = directory_inventory_page(self.repo, self.scope(), 'directory:typed', cursor, limit=1)
            observed.extend(page['institutions'])
            cursor = page['next_cursor']
            if cursor is None:
                break
        self.assertEqual(len(observed), 2)
        self.assertIsNotNone(observed[0]['deduplication_key'])
        self.assertEqual(observed[0]['deduplication_key'], observed[1]['deduplication_key'])

    def test_distinct_institutions_sharing_a_site_are_not_deduplicated(self):
        from app.ingestion_candidate_jobs import admit_candidate
        from app.ingestion_inventory_pagination import directory_inventory_page
        from app.ingestion_listing import enumerate_listing
        from app.source_discovery import discover_target
        self.ready_directory()
        job = self.prepare_directory_handoff()
        discover_target(self.repo, 'directory:typed', job)
        common = {'url': 'https://shared.example.org/', 'jurisdiction': 'state', 'branch': 'executive',
                  'state': 'AA', 'municipality_id': None, 'publisher_role': 'institution'}
        rows = [{**common, 'id': 'one', 'title': 'Institution One', 'institution': 'Institution One', 'institution_id': 'native-one'},
                {**common, 'id': 'two', 'title': 'Institution Two', 'institution': 'Institution Two', 'institution_id': 'native-two'}]
        with patch('collectors.sources.fetch', return_value=json.dumps({'items': rows, 'end': True}).encode()):
            enumerate_listing(self.repo, self.queue.claim(['ingestion_listing']))
        while admission := self.queue.claim(['ingestion_admission']):
            admit_candidate(self.repo, admission)
        with self.repo.connection() as db:
            decisions = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM ingestion_directory_decisions')]
        self.assertCountEqual([item['state'] for item in decisions], ['approved', 'pending'])
        self.assertIn('publisher_identity_unresolved', [item.get('reason') for item in decisions])
        page = directory_inventory_page(self.repo, self.scope(), 'directory:typed')
        self.assertEqual(len(page['institutions']), 2)
        self.assertEqual(sum(item['identity_verified'] for item in page['institutions']), 1)
        pending = next(item for item in page['institutions'] if not item['identity_verified'])
        self.assertEqual(pending['reason'], 'publisher_identity_unresolved')
        self.assertIsNone(pending['candidate_id'])
        self.assertIsNone(pending['deduplication_key'])
        self.assertFalse(pending['relationship_check_available'])

    def test_authenticated_page_endpoint_restricts_scope(self):
        from app import main
        from fastapi import HTTPException
        from platform_fixtures import configure_owner
        from starlette.requests import Request
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        owner = configure_owner(self.repo, self.parent['definition'])
        token = self.repo.login('fixture-owner', 'fixture-password')
        request = Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})
        with patch.object(main, 'REPO', self.repo):
            page = main.inventory_directory_page(request, 'directory:typed', limit=1)
            self.assertEqual(len(page['institutions']), 1)
            preferences = self.repo.get_region_preferences(owner)
            self.repo.set_region_preferences(owner, {**preferences,
                'states': [{'code': 'BB', 'name': 'Other', 'cities': []}]})
            with self.assertRaises(HTTPException) as error:
                main.inventory_directory_page(request, 'directory:typed')
            self.assertEqual(error.exception.status_code, 404)

    def test_unselected_directory_and_malformed_cursor_are_rejected(self):
        from app.ingestion_inventory_pagination import directory_inventory_page
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        with self.assertRaises(LookupError):
            directory_inventory_page(self.repo, self.scope('BB'), 'directory:typed')
        with self.assertRaises(ValueError):
            directory_inventory_page(self.repo, self.scope(), 'directory:typed', 'not-a-valid-cursor')
        with self.assertRaises(ValueError):
            directory_inventory_page(self.repo, self.scope(), 'directory:typed', limit=201)


class InventoryPaginationSqliteTest(InventoryPaginationAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class InventoryPaginationPostgresTest(InventoryPaginationAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
