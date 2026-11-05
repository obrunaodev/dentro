import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from app.ingestion_authority import authority_current
from app.ingestion_registry import reader_status
from app.ingestion_routes import capture_routes
from app.ingestion_storage import transaction
from app.source_validation import validate_candidate
from collectors.registry import validate_source
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts


class ReaderUpgradeAssertions:
    prepare = AdmissionAssertions.prepare

    def upgrade(self, approved=True, outside=False):
        self.prepare()
        entry = self.registry.get(self.source)
        template = {**entry['definition'], 'url': 'https://other.example.net/listing' if outside
                    else entry['url'] + '/listing'}
        entry['reader_template'] = template
        entry['definition'] = {**entry['definition'], 'adapter': 'html', 'config': {'include_root': True}}
        entry['authority_status'] = 'approved' if approved else 'pending'
        self.registry.revise(entry, entry['revision'], 'legacy navigation fixture')
        before = self.registry.get(self.source)
        policy = json.loads((Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json').read_text())
        policy['request_interval_seconds'] = 0
        encoded = json.dumps(policy)
        with transaction(self.repo) as db:
            db.execute('INSERT INTO reference_datasets VALUES (?,?,?)',
                ('discovery_policy.json', encoded, hashlib.sha256(encoded.encode()).hexdigest()))
            fence = capture_routes(db, ['source:' + self.source], 'v2')
            self.queue.enqueue('source_validation', 'validate:' + self.source,
                {'source_id': self.source, '_ingestion_fence': fence}, transaction=db)
        body = json.dumps({'items': [{'id': 'one', 'title': 'Concurso publico - Edital 01/2026',
            'url': entry['url'] + '/concurso/one', 'institution': 'Instituto de Pesquisa', 'published_at': '2026-11-04',
            'original_published_at': '2026-10-01'}], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body) as fetch:
            result = validate_candidate(self.repo, self.source, self.queue.claim(['source_validation']))
        return before, self.registry.get(self.source), result, fetch.call_count

    def test_verified_typed_reader_replaces_navigation_without_changing_authority(self):
        before, after, result, calls = self.upgrade()
        self.assertEqual(result['status'], 'sample_validated')
        self.assertGreater(calls, 0)
        self.assertEqual(after['definition']['adapter'], 'json')
        self.assertEqual(after['url'], before['url'])
        self.assertEqual(after['authority_review'], before['authority_review'])
        self.assertTrue(authority_current(self.repo, self.source))
        with self.repo.connection() as db:
            current = reader_status(db, self.source)
            previous_alias = reader_status(db, validate_source(before['definition'])['id'])
        self.assertEqual(current['state'], 'enumeration_ready')
        self.assertEqual(previous_alias['channel_id'], current['channel_id'])
        self.assertGreater(current['reader_revision'], before['reader']['reader_revision'])

    def test_technical_readiness_cannot_approve_a_pending_publisher(self):
        _, after, result, _ = self.upgrade(approved=False)
        self.assertEqual(result['status'], 'sample_validated')
        self.assertEqual(after['reader']['state'], 'enumeration_ready')
        self.assertEqual(after['authority_status'], 'pending')
        self.assertFalse(authority_current(self.repo, self.source))

    def test_outside_template_cannot_expand_the_publisher_namespace(self):
        before, after, result, calls = self.upgrade(outside=True)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(calls, 0)
        self.assertEqual(after['definition'], before['definition'])
        self.assertEqual(after['url'], before['url'])


class ReaderUpgradeSqliteTest(ReaderUpgradeAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ReaderUpgradePostgresTest(ReaderUpgradeAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
