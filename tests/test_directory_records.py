import copy
import json
import unittest

from backend.collectors.protocols import parse_json
from tests.collector_config import register_source


class DirectoryRecordTest(unittest.TestCase):
    def setUp(self):
        self.source = register_source(adapter='json', config={'items_path': 'items', 'authority_directory': True,
            'fields': {'title': 'name', 'url': 'site', 'institution': 'name'},
            'record_mapping': {'id_path': 'id', 'kind': 'unresolved', 'end_path': 'end'}})
        self.first = {'id': 'one', 'name': 'First institution', 'site': 'https://first.example.org/'}
        self.last = {'id': 'last', 'name': 'Last institution', 'site': 'https://last.example.org/'}

    def parse(self, rows, source=None):
        return parse_json(json.dumps({'items': rows, 'end': True}).encode(),
                          self.source if source is None else source, self.source['url'])

    def test_missing_website_row_does_not_hide_later_institutions(self):
        rows, metadata = self.parse([self.first, {'id': 'missing', 'name': 'Missing website', 'site': None}, self.last])
        self.assertEqual(len(rows), 3)
        self.assertEqual(metadata['raw_rows'], 3)
        self.assertEqual(metadata['excluded_rows'], 0)
        self.assertEqual(metadata['exhaustion'], 'explicit_end')
        self.assertEqual(rows[2]['url'], self.last['site'])
        self.assertEqual(rows[1]['url'], self.source['url'])
        self.assertEqual(rows[1]['observed_links'], [])
        self.assertEqual(rows[1]['reader_issues'][0]['code'], 'directory_row_unreadable')

    def test_social_target_is_not_approved_as_an_institution_website(self):
        rows, _ = self.parse([self.first, {'id': 'social', 'name': 'Social profile', 'site': 'https://www.instagram.com/example/'}, self.last])
        self.assertTrue(rows[1]['reader_issues'])
        self.assertEqual(rows[1]['observed_links'], [])
        self.assertEqual(rows[-1]['url'], self.last['site'])

    def test_repaired_native_row_keeps_its_identity_and_removes_the_gap(self):
        broken = {'id': 'missing', 'name': 'Institution', 'site': None}
        old, _ = self.parse([broken])
        current, _ = self.parse([{**broken, 'site': 'https://fixed.example.org/'}])
        self.assertEqual(current[0]['record_key'], old[0]['record_key'])
        self.assertNotIn('reader_issues', current[0])

    def test_broken_mapping_and_unrelated_structural_failures_still_fail_explicitly(self):
        source = copy.deepcopy(self.source)
        source['config']['fields']['url'] = 'missing.path'
        with self.assertRaisesRegex(ValueError, 'directory url path'):
            self.parse([self.first], source)
        with self.assertRaisesRegex(ValueError, 'object'):
            self.parse([self.first, 'invalid schema', self.last])
        source = copy.deepcopy(self.source)
        source['config'].pop('authority_directory')
        with self.assertRaises(ValueError):
            self.parse([self.first, {'id': 'missing', 'name': 'Missing website', 'site': None}], source)
