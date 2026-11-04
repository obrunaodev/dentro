import json
import tempfile
import unittest
from unittest.mock import patch

from backend.collectors.protocols import parse_json, parse_spreadsheet
from backend.collectors.sources import collect
from tests.collector_config import register_source
from tests import test_spreadsheet_sources as workbooks


class StructuredRecordTest(unittest.TestCase):
    def setUp(self):
        self.config = {'items_path': 'items', 'fields': {'title': 'title', 'url': 'url',
            'published_at': 'date', 'institution': 'issuer'},
            'record_mapping': {'id_path': 'id', 'kind': 'contest_candidate', 'end_path': 'end'}}
        self.source = register_source(adapter='json', config=self.config)
        self.row = {'id': 'one', 'title': 'Analista', 'url': '/concurso', 'date': '04/11/2026', 'issuer': 'Instituto'}

    def test_same_target_url_retains_two_native_records_and_literal_dates(self):
        body = json.dumps({'items': [self.row, {**self.row, 'id': 'two'}], 'end': True}).encode()
        records, metadata = parse_json(body, self.source, self.source['url'])
        self.assertEqual(len(records), 2)
        self.assertNotEqual(records[0]['record_key'], records[1]['record_key'])
        self.assertEqual(records[0]['published_at'], '2026-11-04')
        self.assertEqual(records[0]['field_evidence']['published_at']['literal'], '04/11/2026')
        self.assertEqual(metadata['raw_rows'], 2)
        self.assertEqual(metadata['exhaustion'], 'explicit_end')

    def test_exact_linked_document_is_preserved_as_evidence(self):
        config = {**self.config, 'fields': {**self.config['fields'], 'document_url': 'document'}}
        source = register_source(adapter='json', config=config)
        body = json.dumps({'items': [{**self.row, 'document': 'https://storage.org.br/opaque'}], 'end': True}).encode()
        records, _ = parse_json(body, source, source['url'])
        self.assertEqual(records[0]['document_url'], 'https://storage.org.br/opaque')
        self.assertEqual(records[0]['observed_links'][1]['url'], records[0]['document_url'])

    def test_no_terminal_proof_leaves_a_checkpoint(self):
        body = json.dumps({'items': [self.row], 'end': False}).encode()
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.sources.fetch', return_value=body):
            result = collect(self.source['id'], document_limit=0, inventory_only=True)
        self.assertFalse(result['search_batch']['listing_complete'])
        self.assertEqual(result['search_batch']['blocked'], 'pagination_unproven')

    def test_wrong_terminal_type_and_conflicting_record_ids_fail(self):
        for payload in ({'items': [self.row], 'end': 'true'},
                        {'items': [self.row, {**self.row, 'title': 'Another edition'}], 'end': True}):
            with self.assertRaises(ValueError):
                parse_json(json.dumps(payload).encode(), self.source, self.source['url'])

    def test_published_total_is_reconciled_against_raw_rows(self):
        config = {**self.config, 'pagination': {'parameter': 'page', 'page_size': 2, 'total_path': 'total'}}
        source = register_source(adapter='json', config=config)
        body = json.dumps({'items': [self.row], 'total': 1, 'end': False}).encode()
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.sources.fetch', return_value=body):
            result = collect(source['id'], document_limit=0, inventory_only=True)
        self.assertTrue(result['search_batch']['listing_complete'])
        self.assertEqual(result['search_batch']['pages'][0]['exhaustion'], 'reconciled_total')

    def test_workbook_is_typed_and_preserves_native_row_identity(self):
        source = register_source(adapter='spreadsheet', config={'fields': {'title': 'Title', 'url': 'URL'},
            'record_mapping': {'id_path': 'ID', 'kind': 'publication'}})
        body = workbooks.workbook([['ID', 'Title', 'URL'], ['one', 'Edital', '/concurso'], ['two', 'Edital', '/concurso']])
        rows, metadata = parse_spreadsheet(body, source, source['url'])
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]['record_key'], rows[1]['record_key'])
        self.assertEqual(rows[0]['row'], '2')
        self.assertEqual(metadata['exhaustion'], 'explicit_end')
