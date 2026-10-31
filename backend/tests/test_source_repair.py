import json
import io
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.bootstrap_discovery import initialize_discovery
from app.job_queue import JobQueue
from app.repository import LocalRepository
from app.source_registry import SourceRegistry
from app.source_repair import repair_source
from app.worker import execute_job
from platform_fixtures import seed_registry


class RepairModelHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        decision = self.server.decisions.pop(0)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({'message': {'content': json.dumps(decision)}}).encode())

    def log_message(self, *args):
        pass


class SourceRepairTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = LocalRepository(str(Path(folder.name) / 'repair.db'))
        entry = seed_registry(self.repo, folder.name)
        policy = json.loads((Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json').read_text())
        policy['request_interval_seconds'] = 0
        policy_path = Path(folder.name) / 'discovery_policy.json'
        policy_path.write_text(json.dumps(policy))
        initialize_discovery(self.repo, policy_path)
        self.registry = SourceRegistry(self.repo)
        current = self.registry.get(entry['id'])
        current['definition'] = None
        self.registry.revise(current, current['revision'], 'fixture_unreadable')
        self.source_id = entry['id']
        self.server = HTTPServer(('127.0.0.1', 0), RepairModelHandler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        env = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder.name + '/archive',
                                    'DENTRO_OLLAMA_URL': f'http://127.0.0.1:{self.server.server_port}'})
        env.start()
        self.addCleanup(env.stop)
        self.server.decisions = [{'candidate_index': 0, 'reason': 'Canal observado no portal oficial.'},
            {'official': True, 'scope_matches': True, 'reason': 'Identidade confirmada.',
             'evidence_quote': 'Governo do Fixture state'}]
        queue = JobQueue(self.repo)
        queue.enqueue('source_repair', 'repair-test', {'source_id': self.source_id})
        self.job = queue.claim(['source_repair'])
        self.page = b'<h1>Governo do Fixture state</h1><a href="/editions">Diario Oficial</a>'
        self.listing = b'<a href="/edition.pdf">Edicao 31/10/2026</a>'
        writer = PdfWriter()
        page = writer.add_blank_page(width=600, height=800)
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                                 NameObject('/BaseFont'): NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
        content = DecodedStreamObject()
        text = 'Diario Oficial 31/10/2026. ' + 'Publicacao oficial de atos administrativos. ' * 6
        content.set_data(('BT /F1 12 Tf 10 700 Td (' + text + ') Tj ET').encode())
        page[NameObject('/Contents')] = content
        output = io.BytesIO()
        writer.write(output)
        self.pdf = output.getvalue()

    def repair(self):
        def download(url, **kwargs):
            return self.pdf if url.endswith('.pdf') else self.listing
        with patch('app.source_repair.fetch', return_value=self.page), \
                patch('app.source_validation.fetch', side_effect=download):
            return execute_job(self.repo, self.job, '/unused-snapshot.json')

    def test_observed_verified_and_readable_replacement_is_activated(self):
        result = self.repair()
        self.assertEqual(result['status'], 'repaired')
        entry = self.registry.get(self.source_id)
        self.assertEqual(entry['url'], 'https://publisher.example.org/editions')
        self.assertIsNotNone(entry['definition'])
        self.assertEqual(entry['protocol_validation']['status'], 'sample_validated')
        self.assertTrue(Path(os.environ['DENTRO_SOURCE_ARCHIVE'], result['pages'][0]['archive_key']).exists())

    def test_model_cannot_supply_an_unobserved_url(self):
        self.server.decisions[0]['candidate_index'] = 30
        with self.assertRaisesRegex(ValueError, 'unobserved URL'):
            self.repair()
        self.assertIsNone(self.registry.get(self.source_id)['definition'])

    def test_fabricated_identity_quote_prevents_activation(self):
        self.server.decisions[1]['evidence_quote'] = 'An invented official identity'
        self.assertEqual(self.repair()['status'], 'identity_not_verified')
        self.assertIsNone(self.registry.get(self.source_id)['definition'])

    def test_http_success_without_a_publication_does_not_activate(self):
        self.listing = b'<h1>No publications here</h1>'
        self.assertEqual(self.repair()['status'], 'replacement_not_readable')
        self.assertIsNone(self.registry.get(self.source_id)['definition'])

    def test_no_observed_link_records_failure_without_inventing_candidates(self):
        with patch('app.source_repair.fetch', side_effect=URLError('Name or service not known')):
            result = repair_source(self.repo, self.source_id, self.job)
        self.assertEqual(result['status'], 'no_verified_replacement')
        self.assertEqual(result['candidates'], [])
        self.assertIn('Name or service not known', result['errors'][0]['message'])

    def test_existing_working_reader_is_never_replaced(self):
        self.repair()
        self.assertIsNone(repair_source(self.repo, self.source_id, self.job))
