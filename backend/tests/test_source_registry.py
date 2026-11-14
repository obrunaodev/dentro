from postgres_fixtures import PostgreSQLFixture as LocalRepository
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.bootstrap_registry import import_registry
from app.collection import configured_targets, selected_publication_source
from app.source_registry import SourceRegistry, RegistryNotInitialized
from platform_fixtures import seed_registry, configure_owner


class SourceRegistryTest(unittest.TestCase):
    def test_gazette_queries_use_managed_policy_and_keep_old_evidence_accessible(self):
        from collectors.registry import collection_targets
        definition = self.registry.directory({'scopes': ['state'], 'branches': ['executive'],
            'states': [{'code': 'AA', 'name': 'Fixture state', 'cities': []}]})['items'][0]['definition']
        owner = configure_owner(self.repo, definition)
        prefs = self.repo.get_region_preferences(owner)
        prefs['search_terms'] = ['edital', 'autorização']
        self.repo.set_region_preferences(owner, prefs)
        legacy = collection_targets([{**prefs, 'sources': [definition]}])[0]
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM reference_datasets WHERE name='it_research.json'").fetchone()
            value = json.loads(row['payload']); value['gazette_queries'] = ['concurso']
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='it_research.json'", (json.dumps(value),))
        selected = configured_targets(self.repo, owner)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]['research_context']['search_terms'], ['concurso'])
        self.assertEqual(self.repo.get_region_preferences(owner)['search_terms'], prefs['search_terms'])
        observation = {'source_definition': definition, 'research_context': legacy['research_context']}
        self.assertTrue(selected_publication_source(self.repo, legacy['id'], observation))
        observation['research_context'] = {**legacy['research_context'], 'states': []}
        self.assertFalse(selected_publication_source(self.repo, legacy['id'], observation))

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = LocalRepository(str(Path(self.directory.name) / 'registry.sqlite'))
        self.entry = seed_registry(self.repo, self.directory.name)
        self.registry = SourceRegistry(self.repo)

    def test_import_is_idempotent_without_seed_files_and_does_not_overwrite_live_revisions(self):
        current = self.registry.get(self.entry['id'])
        current['label'] = 'Reviewed name'
        self.registry.revise(current, 1, 'review')
        self.assertFalse(import_registry(self.repo, '/absent/seed')['imported'])
        seed_file = Path(self.directory.name) / 'official_sources.json'
        seed = json.loads(seed_file.read_text())
        seed['sources'][0]['label'] = 'New seed must not overwrite review'
        seed_file.write_text(json.dumps(seed))
        import_registry(self.repo, self.directory.name, merge=True)
        self.assertEqual(self.registry.get(self.entry['id'])['label'], 'Reviewed name')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM registry_source_revisions').fetchone()[0], 2)

    def test_conflicting_revision_is_rejected(self):
        current = self.registry.get(self.entry['id'])
        self.registry.revise(current, 1, 'first')
        with self.assertRaises(ValueError):
            self.registry.revise(current, 1, 'outdated')

    def test_directory_and_vocabulary_are_available_without_reading_seed_files(self):
        with patch.object(Path, 'read_text', side_effect=AssertionError('Runtime attempted to read seed file')):
            self.assertGreater(len(self.registry.dataset('it_research.json')['role_terms']), 100)
            result = self.registry.directory({'scopes': ['state'], 'branches': ['executive'],
                'states': [{'code': 'AA', 'name': 'Fixture state', 'cities': []}]})
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['items'][0]['definition']['registry_id'], self.entry['id'])
        self.assertEqual(result['national_summary']['municipalities_without_discovered_sources'], 1)

    def test_imported_subscription_resolves_current_mapping_and_missing_mapping_disables_it(self):
        preferences = {'scopes': ['state'], 'branches': ['executive'],
                       'states': [{'code': 'AA', 'name': 'Fixture state', 'cities': []}]}
        imported = self.registry.directory(preferences)['items'][0]['definition']
        owner = configure_owner(self.repo, imported)
        previous = configured_targets(self.repo, owner)[0]['id']
        entry = self.registry.get(self.entry['id'])
        entry['definition']['url'] = 'https://publisher.example.org/new-listing'
        self.registry.revise(entry, 1, 'mapping repair')
        self.assertEqual(self.repo.get_collection_sources(owner)[0]['url'], entry['definition']['url'])
        self.assertNotEqual(configured_targets(self.repo, owner)[0]['id'], previous)
        entry = self.registry.get(self.entry['id'])
        entry['definition'] = None
        self.registry.revise(entry, 2, 'mapping requires review')
        self.assertFalse(self.repo.get_collection_sources(owner)[0]['enabled'])
        self.assertEqual(configured_targets(self.repo, owner), [])

    def test_candidates_are_deduplicated_by_observed_url_and_scope(self):
        candidate = {**self.entry, 'id': 'other-discovery-id'}
        self.assertFalse(self.registry.discover(candidate))
        candidate['url'] = 'https://publisher.example.org/another-journal'
        candidate['definition'] = None
        self.assertTrue(self.registry.discover(candidate))
        self.assertFalse(self.registry.discover(candidate))

    def test_publisher_roles_at_the_same_url_keep_separate_source_identities(self):
        candidate = {**self.entry, 'id': 'institution-at-shared-url', 'kind': 'institution', 'definition': None}
        self.assertIsNone(self.registry.identity_for(candidate))
        self.assertTrue(self.registry.discover(candidate))
        self.assertEqual(self.registry.identity_for(candidate), candidate['id'])
        self.assertEqual(self.registry.identity_for(self.entry), self.entry['id'])
        self.assertFalse(self.registry.discover({**candidate, 'id': 'duplicate-institution'}))

    def test_discovery_is_hidden_and_unscheduled_until_explicit_review(self):
        candidate = {**self.entry, 'id': 'pending-candidate', 'url': 'https://publisher.example.org/candidate'}
        self.assertTrue(self.registry.discover(candidate))
        current = self.registry.get(candidate['id'])
        self.assertIsNone(current['definition'])
        self.assertEqual(current['authority_status'], 'pending')
        self.assertNotIn(candidate['id'], self.registry.due())
        self.assertEqual(self.registry.summary()['sources'], 1)
        self.assertEqual(self.registry.summary()['pending_candidates'], 1)
        self.assertEqual(len(self.registry.pending()), 1)
        current['authority_status'] = 'approved'
        self.registry.revise(current, 1, 'human_review')
        self.assertIn(candidate['id'], self.registry.due())
        self.assertEqual(self.registry.summary()['sources'], 2)
        self.assertEqual(self.registry.pending(), [])

    def test_uninitialized_registry_has_no_runtime_file_fallback(self):
        with self.assertRaises(RegistryNotInitialized):
            self.registry.dataset('missing')
