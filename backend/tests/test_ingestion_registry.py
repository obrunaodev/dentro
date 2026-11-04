import copy
import json
import os
import tempfile
import unittest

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
