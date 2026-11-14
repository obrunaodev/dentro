from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import io
import hashlib
import os
import tempfile
import threading
import time
import textwrap
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.bootstrap_discovery import initialize_discovery
from app.job_queue import JobQueue
from app.source_registry import SourceRegistry
from app.source_repair import repair_source, request_source_repair, _observed_candidates
from app.reader_templates import install_reader_templates
from app.source_validation import validate_candidate
from app.worker import execute_job
from platform_fixtures import seed_registry, configure_owner


class RepairModelHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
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
        self.definition = entry['definition']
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
        lines = ' T* '.join('(' + line + ') Tj' for line in textwrap.wrap(text, width=75))
        content.set_data(('BT /F1 12 Tf 10 700 Td 16 TL ' + lines + ' ET').encode())
        # PDF streams must be indirect objects for standards-compliant readers.
        page[NameObject('/Contents')] = writer._add_object(content)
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

    def test_configured_broken_reader_can_be_replaced(self):
        entry = self.registry.get(self.source_id)
        entry['definition'] = self.definition
        entry['protocol_validation'] = {'status': 'sample_validated'}
        self.registry.revise(entry, entry['revision'], 'fixture_broken_reader')
        owner = configure_owner(self.repo, {**self.definition, 'registry_id': self.source_id})
        from app.collection import configured_targets
        runtime_id = configured_targets(self.repo, owner)[0]['id']
        self.repo.record_source_run(runtime_id, {'status': 'failed', 'checked_at': '2026-10-31T12:00:00Z',
            'observations': []}, expected_checkpoint=self.repo.source_checkpoint(runtime_id))
        self.assertEqual(self.repair()['status'], 'repaired')

    def test_completed_repair_has_a_cooldown(self):
        queue = JobQueue(self.repo)
        request_source_repair(self.repo, self.source_id)
        job = queue.claim(['source_repair'])
        queue.finish(job)
        self.assertIsNone(request_source_repair(self.repo, self.source_id))

    def test_repair_does_not_mistake_the_evidence_page_self_link_for_a_replacement(self):
        entry = self.registry.get(self.source_id)
        body = ('<a href="' + entry['provenance_url'] + '">Diario Oficial</a>'
                '<a href="/editions">Diario Oficial</a>').encode()
        result = {'pages': [], 'errors': []}
        with patch('app.source_repair.fetch', return_value=body):
            candidates = _observed_candidates(entry, self.registry.dataset('discovery_policy.json'), result)
        self.assertEqual([item['url'] for item in candidates], ['https://publisher.example.org/editions'])

    def test_model_cannot_supply_an_unobserved_url(self):
        self.server.decisions[0]['candidate_index'] = 30
        result = self.repair()
        self.assertEqual(result['status'], 'failed')
        self.assertIn('unobserved URL', result['errors'][-1]['message'])
        self.assertEqual(self.server.request['format']['properties']['candidate_index']['enum'], [0, None])
        self.assertIsNone(self.registry.get(self.source_id)['definition'])

    def test_exhausted_repair_is_retried_after_a_daily_cooldown(self):
        queue = JobQueue(self.repo)
        key = 'source_repair:' + self.source_id
        queue.enqueue('source_repair', key, {'source_id': self.source_id}, max_attempts=1)
        job = queue.claim(['source_repair'])
        queue.finish(job, 'Temporary model failure')
        request_source_repair(self.repo, self.source_id)
        self.assertEqual(queue.get(key)['state'], 'dead')
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET updated_at=? WHERE id=?', (int(time.time()) - 86401, job['id']))
        request_source_repair(self.repo, self.source_id)
        self.assertEqual(queue.get(key)['state'], 'queued')
        self.assertEqual(queue.get(key)['attempts'], 0)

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

    def recipe_file(self):
        entry = self.registry.get(self.source_id)
        recipe = {'source_id': self.source_id, 'expected_url': entry['url'], 'reader': {
            'url': 'https://publisher.example.org/api', 'adapter': 'json', 'role': 'gazette',
            'config': {'items_path': 'data', 'fields': {'title': 'title', 'url': 'url', 'published_at': 'date'}}},
            'evidence': [{'url': entry['provenance_url'], 'sha256': hashlib.sha256(self.page).hexdigest()}]}
        path = Path(os.environ['DENTRO_SOURCE_ARCHIVE']).parent / 'recipes.json'
        path.write_text(json.dumps({'schema_version': 1, 'readers': [recipe]}))
        return path

    def test_shared_protocol_resolves_parameters_and_preserves_runtime_dates(self):
        path = self.recipe_file()
        data = json.loads(path.read_bytes())
        template = data['readers'][0]['reader']
        template['config']['request'] = {'query': {'org': '{organization}', 'date': '{{from_date}}'}}
        data['protocols'] = {'public-list': template}
        data['readers'][0]['reader'] = {'protocol': 'public-list', 'parameters': {'organization': '21'}}
        path.write_text(json.dumps(data))
        self.assertEqual(install_reader_templates(self.repo, path), [self.source_id])
        config = self.registry.get(self.source_id)['reader_template']['config']
        self.assertEqual(config['request']['query'], {'org': '21', 'date': '{from_date}'})
        data['readers'][0]['reader']['protocol'] = 'missing'
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'Invalid shared reader protocol'):
            install_reader_templates(self.repo, path)

    def test_reviewed_json_recipe_is_staged_then_enabled_only_after_real_pdf_extraction(self):
        path = self.recipe_file()
        self.assertEqual(install_reader_templates(self.repo, path), [self.source_id])
        self.assertIsNone(self.registry.get(self.source_id)['definition'])
        self.assertEqual(install_reader_templates(self.repo, path), [])
        payload = b'{"data":[{"title":"Diario Oficial","url":"/edition.pdf","date":"2026-10-31"}]}'
        with patch('collectors.sources.fetch', return_value=payload), patch('collectors.documents.fetch', return_value=self.pdf):
            result = validate_candidate(self.repo, self.source_id, self.job)
        entry = self.registry.get(self.source_id)
        self.assertEqual(result['status'], 'sample_validated')
        self.assertEqual(entry['url'], 'https://publisher.example.org/api')
        self.assertEqual(entry['definition']['adapter'], 'json')

    def test_reader_recipe_cannot_override_rejection_or_change_scope(self):
        path = self.recipe_file()
        current = self.registry.get(self.source_id)
        current['authority_status'] = 'rejected'
        self.registry.revise(current, current['revision'], 'fixture_rejection')
        self.assertEqual(install_reader_templates(self.repo, path), [])
        data = json.loads(path.read_bytes())
        data['readers'][0]['reader']['branch'] = 'judiciary'
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'cannot change publisher identity'):
            install_reader_templates(self.repo, path)

    def test_institution_homepage_text_alone_cannot_validate_a_publication_reader(self):
        path = self.recipe_file()
        data = json.loads(path.read_bytes())
        data['readers'][0]['reader'].update(adapter='html', role='institution', config={'include_root': True})
        path.write_text(json.dumps(data))
        install_reader_templates(self.repo, path)
        html = b'<h1>Concurso publico edital 31/10/2026</h1><p>Navigation without any publication.</p>'
        with patch('collectors.sources.fetch', return_value=html), patch('collectors.documents.fetch', return_value=html):
            result = validate_candidate(self.repo, self.source_id, self.job)
        self.assertEqual(result['status'], 'unsupported')
        self.assertIsNone(self.registry.get(self.source_id)['definition'])

    def test_institution_reader_follows_observed_notice_link_and_extracts_its_pdf(self):
        path = self.recipe_file()
        data = json.loads(path.read_bytes())
        data['readers'][0]['reader'].update(adapter='html', role='institution', config={'include_root': True})
        path.write_text(json.dumps(data))
        install_reader_templates(self.repo, path)
        html = b'<h1>Concurso publico</h1><a href="/edition.pdf">Edital de abertura do concurso</a>'
        with patch('collectors.sources.fetch', return_value=html), \
                patch('collectors.documents.fetch', side_effect=lambda url, **kwargs: self.pdf if url.endswith('.pdf') else html):
            result = validate_candidate(self.repo, self.source_id, self.job)
        entry = self.registry.get(self.source_id)
        self.assertEqual(result['status'], 'sample_validated')
        self.assertTrue(entry['protocol_validation']['samples'][0]['url'].endswith('/edition.pdf'))

    def test_model_form_cannot_validate_an_institution_publication_reader(self):
        path = self.recipe_file()
        data = json.loads(path.read_bytes())
        data['readers'][0]['reader'].update(adapter='html', role='institution',
                                          config={'include_root': True, 'exclude_terms': ['modelo']})
        path.write_text(json.dumps(data))
        install_reader_templates(self.repo, path)
        html = b'<h1>Concurso publico</h1><a href="/modelo-edital.pdf">Modelo de edital de concurso publico</a>'
        with patch('collectors.sources.fetch', return_value=html), patch('collectors.documents.fetch', return_value=html) as network:
            result = validate_candidate(self.repo, self.source_id, self.job)
        self.assertEqual(result['status'], 'unsupported')
        self.assertTrue(all(not call.args[0].endswith('.pdf') for call in network.call_args_list))
