"""Qualify observed official section readers without granting legal authority or coverage."""
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.source_validation import probe_source
from collectors.institution_sections import parse_sections_listing
from test_ingestion_institution_sections import entry, group, page


class SectionValidationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        root = Path(__file__).resolve().parents[1] / 'reference_data'
        self.policy = json.loads((root / 'discovery_policy.json').read_text())
        self.coverage = json.loads((root / 'coverage_policy.json').read_text())

    def probe(self, source, body):
        with patch('app.source_validation.fetch', return_value=body) as fetch:
            result = probe_source(source, self.policy, self.coverage)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(fetch.call_args.args, (source['url'],))
        return result

    def test_captured_official_interface_acquires_reader_without_legal_identity(self):
        artifact = json.loads((Path(__file__).resolve().parents[2]
            / 'tests/fixtures/collectors/institution_sections_rendered.json').read_text())
        body = gzip.decompress(base64.b64decode(artifact['body']))
        self.assertEqual(hashlib.sha256(body).hexdigest(), artifact['sha256'])
        source = entry(artifact['requested_url'])
        result = self.probe(source, body)
        self.assertEqual(result['reason'], 'institution_sections_structure_verified')
        self.assertEqual(source['authority_status'], 'pending')
        self.assertEqual(result['sections_acquisition']['observed_sections'], 9)
        self.assertFalse(result['historical_coverage_verified'])
        self.assertFalse(result['listing_receipt']['complete'])
        self.assertFalse(result['document_extraction_verified'])
        records, _ = parse_sections_listing(body, {**source['proposed_definition'], 'id': source['id']}, source['url'])
        self.assertTrue(all(record['institution'] is None for record in records))
        self.assertTrue(all(record['contest_metadata']['notice_id'] is None for record in records))

    def test_unrelated_institution_uses_the_same_observed_structure(self):
        source = entry('https://other.example.net/selecao/')
        source.update(label='Outra instituição', id='other-institution')
        result = self.probe(source, page('<h4>2026</h4>' + group('alpha', 'Técnico')))
        self.assertEqual(result['reason'], 'institution_sections_structure_verified')
        self.assertEqual(source['proposed_definition']['url'], source['url'])
        self.assertEqual(source['proposed_definition']['config']['record_reader']['mode'], 'institution_sections')
        self.assertFalse(result['listing_receipt']['complete'])
