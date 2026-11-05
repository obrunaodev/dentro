import copy
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.ingestion_registry import backfill_channels, reader_status, retain_listing_coverage, validate_reader_result
from app.ingestion_storage import transaction
from app.source_registry import SourceRegistry
from platform_fixtures import seed_registry
import test_ingestion_contracts as contracts


class RegistryAssertions:
    def seed(self):
        with tempfile.TemporaryDirectory() as folder:
            self.entry = seed_registry(self.repo, folder)
        backfill_channels(self.repo)
        self.registry = SourceRegistry(self.repo)

    def typed(self):
        self.seed()
        entry = self.registry.get(self.entry['id'])
        entry['definition']['config'] = {'fields': {'title': 'title', 'url': 'url'},
            'record_mapping': {'kind': 'publication', 'id_path': 'id'}}
        entry['definition']['adapter'] = 'json'
        self.registry.revise(entry, entry['revision'], 'configured typed reader')
        entry = self.registry.get(entry['id'])
        with transaction(self.repo) as db:
            validate_reader_result(db, entry, {'status': 'sample_validated', 'enumeration_verified': True})
        return entry

    def legacy_duplicate(self):
        self.seed()
        duplicate = {**self.entry, 'id': 'duplicate'}
        with self.repo.connection() as db:
            db.execute('''INSERT INTO registry_sources(id,jurisdiction,branch,state,municipality_id,url,payload,updated_at,authority_status)
                VALUES (?,?,?,?,?,?,?,?,'seeded')''',
                (duplicate['id'], duplicate['jurisdiction'], duplicate['branch'], duplicate['geography']['state'],
                 duplicate['geography']['municipality_id'], duplicate['url'], json.dumps(duplicate), '2026-11-04T00:00:00Z'))
        return duplicate

    def test_ambiguous_legacy_aliases_are_retained_without_stopping_the_backfill(self):
        from collectors.registry import validate_source
        duplicate = self.legacy_duplicate()
        alias = validate_source(self.entry['definition'])['id']
        with self.repo.connection() as db:
            original = db.execute('SELECT channel_id FROM ingestion_channel_aliases WHERE source_id=?', (alias,)).fetchone()[0]
        result = backfill_channels(self.repo)
        self.assertTrue(result['complete'])
        self.assertEqual(result['processed'], 2)
        self.assertEqual(result['ambiguous_aliases'], 1)
        self.assertEqual(backfill_channels(self.repo)['ambiguous_aliases'], 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_channels').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT channel_id FROM ingestion_channel_aliases WHERE source_id=?', (alias,)).fetchone()[0], original)
            self.assertEqual(reader_status(db, alias)['receipt']['reason'], 'ambiguous_registry_alias')
            self.assertIsNone(reader_status(db, alias)['channel_id'])
            for source in (self.entry['id'], duplicate['id']):
                entry = SourceRegistry(self.repo).get(source)
                validate_reader_result(db, entry, {'status': 'sample_validated', 'enumeration_verified': True})
                self.assertEqual(reader_status(db, source)['state'], 'unconfigured')

    def test_ambiguous_current_reader_cannot_bind_an_account_alias(self):
        from app.ingestion_registry import bind_observed_channel
        from app.ingestion_routes import RouteChanged
        self.legacy_duplicate()
        backfill_channels(self.repo)
        with transaction(self.repo) as db:
            with self.assertRaisesRegex(RouteChanged, 'competing publisher'):
                bind_observed_channel(db, 'account-derived', {**self.entry['definition'], 'registry_id': self.entry['id']})
            self.assertIsNone(db.execute("SELECT channel_id FROM ingestion_channel_aliases WHERE source_id='account-derived'").fetchone())

    def test_a_new_unambiguous_recipe_can_progress_while_the_old_alias_stays_retained(self):
        from collectors.registry import validate_source
        self.legacy_duplicate()
        alias = validate_source(self.entry['definition'])['id']
        backfill_channels(self.repo)
        entry = self.registry.get(self.entry['id'])
        entry['url'] = entry['definition']['url'] = 'https://publisher.example.org/revised-listing'
        self.registry.revise(entry, entry['revision'], 'new explicit namespace fixture')
        current = self.registry.get(entry['id'])
        with transaction(self.repo) as db:
            validate_reader_result(db, current, {'status': 'sample_validated'})
            self.assertEqual(reader_status(db, current['id'])['state'], 'navigation_only')
            self.assertEqual(reader_status(db, alias)['state'], 'unconfigured')

    def test_reader_change_preserves_channel_aliases_and_old_coverage(self):
        self.seed()
        entry = self.registry.get(self.entry['id'])
        channel = entry['reader']['channel_id']
        with self.repo.connection() as db:
            old_aliases = [row[0] for row in db.execute('SELECT source_id FROM ingestion_channel_aliases')]
            db.execute('INSERT INTO ingestion_coverage VALUES (?,?,?,?,?,?,?,?)',
                (channel, 1, 'scope-fixture', 'window-fixture', 'listing_enumeration', 'bounded_complete', '{}', 0))
        entry['definition']['url'] = 'https://publisher.example.org/revised-listing'
        self.registry.revise(entry, entry['revision'], 'endpoint changed')
        updated = self.registry.get(entry['id'])
        self.assertEqual(updated['reader']['channel_id'], channel)
        self.assertEqual(updated['reader']['reader_revision'], 2)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_channels').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT reader_revision FROM ingestion_coverage').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_coverage WHERE reader_revision=2').fetchone()[0], 0)
            for alias in old_aliases:
                self.assertEqual(reader_status(db, alias)['channel_id'], channel)
        backfill_channels(self.repo)
        self.assertEqual(self.registry.get(entry['id'])['reader']['reader_revision'], 2)

    def test_readable_pdf_cannot_approve_authority_or_prove_enumeration(self):
        self.seed()
        entry = self.registry.get(self.entry['id'])
        entry['authority_status'] = 'pending'
        entry['protocol_validation'] = {'status': 'sample_validated'}
        self.registry.revise(entry, entry['revision'], 'protocol_sample_validation')
        stored = self.registry.get(entry['id'])
        self.assertEqual(stored['authority_status'], 'pending')
        self.assertEqual(stored['reader']['state'], 'navigation_only')

    def test_coverage_requires_connected_receipts_from_the_first_page(self):
        entry = self.typed()
        definition = copy.deepcopy(entry['definition'])
        definition['config']['pagination'] = {'start': 1}
        window = {'from_date': '2026-11-01', 'to_date': '2026-11-04'}
        first = {'source': entry['id'], 'start_date': window['from_date'], 'end_date': window['to_date'], 'page': 1}
        second = {**first, 'page': 2}

        def save(request, following, proof):
            run = {'source': entry['id'], 'source_definition': definition, 'search_batch': {
                'requested_window': window, 'listing_complete': following is None, 'failure': None,
                'pages': [{'request_cursor': request, 'next_cursor': following, 'exhaustion': proof}]}}
            with transaction(self.repo) as db:
                retain_listing_coverage(db, run)
                row = db.execute('SELECT state,payload FROM ingestion_coverage').fetchone()
                return row['state'], json.loads(row['payload'])

        self.assertEqual(save(second, None, 'explicit_end')[0], 'partial')
        state, payload = save(first, second, 'unknown')
        self.assertEqual(state, 'bounded_complete')
        self.assertEqual(payload['chain']['pages'], 2)
        self.assertFalse(payload['national_coverage_verified'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_coverage WHERE stage='edition_indexing'").fetchone()[0], 0)

    def test_unproven_end_is_blocked_and_not_lost_by_a_later_terminal_page(self):
        entry = self.typed()
        cursor = {'start_date': '2026-11-01', 'end_date': '2026-11-04', 'page': 1}
        run = {'source': entry['id'], 'source_definition': entry['definition'], 'search_batch': {
            'requested_window': {'from_date': cursor['start_date'], 'to_date': cursor['end_date']},
            'listing_complete': False, 'failure': 'pagination_unproven',
            'pages': [{'request_cursor': cursor, 'next_cursor': cursor, 'exhaustion': 'unknown'}]}}
        with transaction(self.repo) as db:
            retain_listing_coverage(db, run)
            self.assertEqual(db.execute('SELECT state FROM ingestion_coverage').fetchone()[0], 'blocked')


class IngestionRegistryTest(RegistryAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionRegistryPostgresTest(RegistryAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_concurrent_alias_backfills_do_not_deadlock_or_choose_a_publisher(self):
        self.legacy_duplicate()
        barrier = Barrier(2)
        def backfill(after):
            barrier.wait(timeout=10)
            return backfill_channels(self.repo, after, 1)
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(backfill, ['', 'duplicate']))
        self.assertEqual([row['processed'] for row in result], [1, 1])
        self.assertEqual(backfill_channels(self.repo)['ambiguous_aliases'], 1)

    def test_crossed_duplicate_aliases_lock_the_complete_batch_before_reader_rows(self):
        self.seed()
        for source_id, path in (('a1', 'one'), ('a2', 'two'), ('b1', 'two'), ('b2', 'one')):
            entry = copy.deepcopy(self.entry)
            entry.update(id=source_id, url='https://publisher.example.org/' + path)
            entry['definition']['url'] = entry['url']
            with self.repo.connection() as db:
                db.execute('''INSERT INTO registry_sources(id,jurisdiction,branch,state,municipality_id,url,payload,updated_at,authority_status)
                    VALUES (?,?,?,?,?,?,?,?,'seeded')''', (source_id, entry['jurisdiction'], entry['branch'],
                    entry['geography']['state'], entry['geography']['municipality_id'], entry['url'], json.dumps(entry), '2026-11-04T00:00:00Z'))
        barrier = Barrier(2)
        def backfill(after):
            barrier.wait(timeout=10)
            return backfill_channels(self.repo, after, 2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(backfill, ['', 'a2']))
        self.assertEqual([row['processed'] for row in result], [2, 2])
        self.assertEqual(backfill_channels(self.repo)['ambiguous_aliases'], 2)
