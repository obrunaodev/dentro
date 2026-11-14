from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from app.job_queue import JobQueue
from app.source_agent import assess_source
from app.source_registry import SourceRegistry
from platform_fixtures import seed_registry


class ModelHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        body = json.dumps({'message': {'content': json.dumps(self.server.decision)}}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class SourceAgentTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = LocalRepository(str(Path(folder.name) / 'agent.db'))
        entry = seed_registry(self.repo, folder.name)
        self.registry = SourceRegistry(self.repo)
        self.registry.discover({**entry, 'id': 'candidate', 'url': 'https://publisher.example.org/new'})
        self.server = HTTPServer(('127.0.0.1', 0), ModelHandler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        environment = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder.name + '/archive',
            'DENTRO_OLLAMA_URL': f'http://127.0.0.1:{self.server.server_port}'})
        environment.start()
        self.addCleanup(environment.stop)
        self.server.decision = {'official': True, 'scope_matches': True, 'reason': 'Identidade confirmada.',
                                'evidence_quote': 'Governo do Fixture state'}
        self.body = b'<h1>Governo do Fixture state</h1><a href="/new">Diario Oficial</a>'
        self.queue = JobQueue(self.repo)
        self.queue.enqueue('source_assessment', 'agent-test', {'source_id': 'candidate'})
        self.job = self.queue.claim(['source_assessment'])

    def assess(self):
        with patch('app.source_agent.fetch', return_value=self.body):
            return assess_source(self.repo, 'candidate', self.job)

    def test_approves_with_literal_evidence_and_observed_link_without_inventing_adapter(self):
        assessment = self.assess()
        current = self.registry.get('candidate')
        self.assertEqual(current['authority_status'], 'approved')
        self.assertIsNone(current['definition'])
        self.assertEqual(assessment['model'], 'qwen3:30b-a3b')
        self.assertTrue(Path(os.environ['DENTRO_SOURCE_ARCHIVE'], assessment['evidence']['archive_key']).exists())
        self.assertIn('Judiciário e Legislativo não precisam de chancela do Executivo', self.server.request['messages'][0]['content'])
        self.assertEqual(self.server.request['format']['type'], 'object')
        self.assertEqual(self.server.request['format']['properties']['evidence_quote']['maxLength'], 200)

    def test_model_cannot_approve_a_directory_candidate_without_typed_proof(self):
        current = self.registry.get('candidate')
        current['discovery_evidence'] = {'official_directory': {'url': current['provenance_url'],
                                                                 'sha256': 'a' * 64, 'archive_key': 'fixture'}}
        self.registry.revise(current, current['revision'], 'directory fixture')
        result = self.assess()
        current = self.registry.get('candidate')
        self.assertTrue(result['official'])
        self.assertEqual(current['authority_status'], 'pending')
        self.assertIsNone(current['definition'])

    def test_directory_candidate_is_not_queued_for_model_assessment(self):
        from app.research_workflow import _queue_assessments
        candidate = self.registry.get('candidate')
        candidate['discovery_evidence'] = {'method': 'typed_official_directory'}
        self.assertEqual(_queue_assessments(self.repo, [candidate], False), 0)
        self.assertIsNone(self.queue.get('source_assessment:candidate'))

    def test_fabricated_quote_cannot_approve_source(self):
        self.server.decision['evidence_quote'] = 'This sentence is not on the page'
        self.assess()
        self.assertEqual(self.registry.get('candidate')['authority_status'], 'pending')

    def test_visible_literal_official_url_can_establish_observed_link(self):
        self.body = b'<h1>Governo do Fixture state</h1><p>https://publisher.example.org/new</p>'
        self.assess()
        self.assertEqual(self.registry.get('candidate')['authority_status'], 'approved')

    def test_script_url_cannot_establish_observed_link(self):
        self.body = b'<h1>Governo do Fixture state</h1><script>https://publisher.example.org/new</script>'
        self.assess()
        self.assertEqual(self.registry.get('candidate')['authority_status'], 'pending')

    def test_missing_link_cannot_approve_even_when_model_says_yes(self):
        self.body = b'<h1>Governo do Fixture state</h1>'
        self.assess()
        self.assertEqual(self.registry.get('candidate')['authority_status'], 'pending')

    def test_scope_mismatch_remains_excluded_and_has_a_recorded_reason(self):
        self.server.decision.update(scope_matches=False, reason='Outra localidade.')
        self.assess()
        current = self.registry.get('candidate')
        self.assertEqual(current['authority_status'], 'pending')
        self.assertEqual(current['agent_assessment']['reason'], 'Outra localidade.')

    def test_invalid_model_boolean_is_rejected(self):
        self.server.decision['official'] = 'true'
        with self.assertRaises(ValueError):
            self.assess()
        self.assertEqual(self.registry.get('candidate')['authority_status'], 'pending')

    def test_model_change_rechecks_a_cached_inconclusive_identity(self):
        self.server.decision['scope_matches'] = False
        first = self.assess()
        with patch.dict(os.environ, {'DENTRO_SOURCE_MODEL': 'replacement-model'}):
            second = self.assess()
        self.assertNotEqual(first['model'], second['model'])
        self.assertEqual(self.registry.get('candidate')['agent_assessment']['model'], 'replacement-model')
        self.assertEqual(self.server.request['model'], 'replacement-model')
