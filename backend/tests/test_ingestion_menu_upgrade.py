"""Requalify legacy menu recipes before changing their collection revision."""
import copy
import unittest
from unittest.mock import patch

import test_ingestion_cefet_canary as canary
from app.source_validation import _install_validated_recipe, probe_source


class MenuUpgradeTest(unittest.TestCase):
    setUp = canary.CefetCanarySqliteTest.setUp
    prepare = canary.CefetCanarySqliteTest.prepare
    record = canary.CefetCanarySqliteTest.record
    run_job = canary.CefetCanarySqliteTest.run_job
    repository = staticmethod(canary.CefetCanarySqliteTest.repository)
    archives = canary.CefetCanarySqliteTest.archives

    def legacy(self):
        canary.CefetCanarySqliteTest.test_actual_validation_worker_acquires_menu_candidates_without_claiming_full_coverage(self)
        artifact, pages = self.archives()
        entry = self.registry.get(self.source)
        for key in ('definition', 'reader_template'):
            entry[key] = copy.deepcopy(entry[key])
            entry[key]['config']['record_reader'].pop('membership_policy')
        self.registry.revise(entry, entry['revision'], 'isolated legacy menu capability')
        return self.registry.get(self.source), pages[artifact['requests'][0]['requested_url']]

    def test_verified_old_menu_recheck_changes_recipe_without_mutating_original_template(self):
        entry, body = self.legacy()
        original = copy.deepcopy(entry['reader_template'])
        old_revision = entry['reader']['reader_revision']
        with patch('collectors.sources.fetch', return_value=body):
            result = probe_source(entry, self.registry.dataset('discovery_policy.json'),
                                  self.registry.dataset('coverage_policy.json'))
        self.assertEqual(result['status'], 'sample_validated')
        self.assertEqual(entry['reader_template'], original)
        _install_validated_recipe(entry, result)
        self.assertEqual(entry['definition']['config']['record_reader']['membership_policy'], 1)
        self.registry.revise(entry, entry['revision'], 'verified isolated menu capability')
        self.assertGreater(self.registry.get(self.source)['reader']['reader_revision'], old_revision)

    def test_failed_old_menu_recheck_does_not_install_new_capability(self):
        entry, _ = self.legacy()
        original = copy.deepcopy(entry['definition'])
        with patch('collectors.sources.fetch', return_value=b'<main>Publisher maintenance</main>'):
            result = probe_source(entry, self.registry.dataset('discovery_policy.json'),
                                  self.registry.dataset('coverage_policy.json'))
        self.assertFalse(result.get('enumeration_verified', False))
        _install_validated_recipe(entry, result)
        self.assertEqual(entry['definition'], original)
        self.assertNotIn('proposed_definition', entry)


if __name__ == '__main__':
    unittest.main()
