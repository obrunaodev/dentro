"""Keep later evidence distinguishable from what a historical snapshot actually knew."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.ingestion_projection import project_workspace
from tools.replay_projection_clocks import replay_projection_clocks


class HistoricalClockBoundaryTest(unittest.TestCase):
    def test_copy_connection_locator_is_usable_by_cpu_supervisor(self):
        from app.ingestion_supervisor import ExecutionRepository
        from tools.validate_c12_production_copy import COPY_CONNINFO
        locator = {'database_url': COPY_CONNINFO}
        self.assertEqual(ExecutionRepository(locator).locator, locator)

    def test_fixture_source_can_be_added_to_initialized_registry(self):
        from app.source_registry import SourceRegistry
        from platform_fixtures import seed_registry
        with tempfile.TemporaryDirectory() as folder:
            repo = LocalRepository(str(Path(folder) / 'test.db'))
            with repo.connection() as db:
                db.execute("INSERT INTO registry_imports VALUES ('existing-import', '2026-01-01', '{}')")
            entry = seed_registry(repo, folder)
            self.assertEqual(SourceRegistry(repo).get(entry['id'])['id'], entry['id'])
            with repo.connection() as db:
                self.assertIsNotNone(db.execute("SELECT 1 FROM registry_imports WHERE digest='existing-import'").fetchone())

    def test_production_validation_requires_an_isolated_network_marker(self):
        from tools.validate_c12_production_copy import main
        with patch.dict('os.environ', {'DENTRO_C12_ISOLATED_COPY': '0', 'PGHOST': '127.0.0.1'}):
            with self.assertRaisesRegex(ValueError, 'explicit isolated-copy'):
                main()

    def test_production_validation_requires_page_checksums_as_well_as_manifest(self):
        from tools.validate_c12_production_copy import main
        with patch.dict('os.environ', {'DENTRO_C12_ISOLATED_COPY': '1', 'PGHOST': '127.0.0.1'}), \
             patch.object(Path, 'read_text', return_value='{"physical_backup_verified": true}'):
            with self.assertRaisesRegex(ValueError, 'has not passed pg_checksums'):
                main()

    def test_knowledge_cannot_precede_the_decision_or_be_naive(self):
        legal = datetime(2026, 11, 6, tzinfo=timezone.utc)
        for knowledge in (datetime(2026, 11, 5, tzinfo=timezone.utc), datetime(2026, 11, 8)):
            with self.subTest(knowledge=knowledge), self.assertRaises(ValueError):
                project_workspace(None, {'payload': {'workspace_id': 'not-read'}},
                                  now=legal, evidence_as_of=knowledge)
            with self.assertRaises(ValueError):
                replay_projection_clocks(None, None, {'not-read'}, legal, knowledge)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DOCLING') == '1', 'CPU Docling runtime is not configured')
class HistoricalKnowledgeReplayTest(unittest.TestCase):
    def test_original_observation_times_survive_both_replay_modes(self):
        from tools import replay_c12_cgu_allocation as replay
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_REPLAY_OUTPUT': folder}):
            result = unittest.TestResult()
            replay.AllocationReplay().run(result)
            self.assertTrue(result.wasSuccessful(), (result.errors, result.failures))
            receipt = json.loads((Path(folder) / 'cgu-allocation.json').read_text())
        self.assertTrue(receipt['observations_unchanged'])
        self.assertFalse(receipt['strict_knowledge_cutoff']['quantity_available_at_cutoff'])
        self.assertTrue(receipt['strict_knowledge_cutoff']['active_items'])
        self.assertEqual(receipt['retrospective_later_knowledge']['active_items'], [])
        self.assertEqual(receipt['current_clock_canary']['active_items'], [])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ProductionCopyPrivacyTest(unittest.TestCase):
    from test_ingestion_contracts import IngestionContractsTest, IngestionPostgresTest
    setUp = IngestionContractsTest.setUp
    repository = IngestionPostgresTest.repository

    def test_additive_columns_preserve_original_account_hashes_but_profile_changes_do_not(self):
        import psycopg
        from tools.validate_c12_production_copy import _private_snapshot
        owner = self.repo.create_user('copy-guard', 'private-fixture-password')
        self.repo.set_profile(owner, 'PRIVATE_ORIGINAL_PROFILE')
        with psycopg.connect(self.repo.database_url) as db:
            original = _private_snapshot(db, [owner])
            db.execute('ALTER TABLE users ADD COLUMN validation_optional TEXT')
            self.assertEqual(_private_snapshot(db, [owner], original), original)
            db.execute('UPDATE users SET profile_text=%s WHERE id=%s', ('PRIVATE_CHANGED_PROFILE', owner))
            self.assertNotEqual(_private_snapshot(db, [owner], original), original)
        self.assertNotIn('PRIVATE_ORIGINAL_PROFILE', repr(original))
