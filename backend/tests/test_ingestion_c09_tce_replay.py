"""Verify the real TCE event has two distinct lists and an operative homologation."""
import base64
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from collectors.auxiliary_recipe_discovery import infer_event_mapping
from app.pdf_text import native_pdf_page

ROOT = Path(__file__).resolve().parents[2] / 'docs/verification'


class TceEventReplayTest(unittest.TestCase):
    def test_two_real_event_document_lists_have_distinct_literal_dom_links(self):
        artifact = json.loads((ROOT / 'ingestion-v2-c09-tce-capture.json').read_text())
        dom = gzip.decompress(base64.b64decode(artifact['dom']['body']))
        self.assertEqual(hashlib.sha256(dom).hexdigest(), artifact['dom']['sha256'])
        api = base64.b64decode(artifact['capture']['event']['body_base64'])
        self.assertEqual(hashlib.sha256(api).hexdigest(), artifact['capture']['event']['sha256'])
        event = json.loads(api)
        mapping = infer_event_mapping(artifact['request']['permission']['exact'][0], dom, artifact['capture'])
        self.assertEqual(mapping['publication_pointers'], ['/arquivosEdital', '/arquivosGabarito'])
        self.assertEqual([len(event['arquivosEdital']), len(event['arquivosGabarito'])], [32, 42])
        self.assertTrue(any('D66F2734C9E669CAEB797BCE1463C0A6EC6947F4901DF680CFA361C4CE991174.pdf' == row['nomeArquivo']
                            for row in event['arquivosEdital']))

    def test_both_real_lists_replay_as_one_bounded_event(self):
        from collectors.auxiliary_event_records import captured_event_record
        from collectors.browser_client import RenderedBody
        from collectors.http_cache import _ResponseBody
        artifact = json.loads((ROOT / 'ingestion-v2-c09-tce-capture.json').read_text())
        transport = json.loads((ROOT / 'ingestion-v2-c09-tce-transport.json').read_text())
        originals = []
        for item in transport:
            raw = gzip.decompress(base64.b64decode(item['body']))
            self.assertEqual(hashlib.sha256(raw).hexdigest(), item['http_evidence']['sha256'])
            originals.append(_ResponseBody(raw, item['http_evidence']))
        shell, script = originals
        raw_dom = gzip.decompress(base64.b64decode(artifact['dom']['body']))
        report = artifact['capture']
        page = artifact['request']['permission']['exact'][0]
        mapping = infer_event_mapping(page, raw_dom, report)
        capture = artifact['request']['capture']
        descriptor = {'version': 1, 'canonical_page_url': page, 'endpoint_url': capture['event_url'],
            'title_binding': 'displayed_heading', **mapping, 'page_sha256': hashlib.sha256(shell).hexdigest(),
            'script': {'url': capture['script_url'], 'sha256': capture['script_sha256'],
                       'endpoint_literal': capture['event_url'].rsplit('/', 1)[0]},
            'parent': {'registry_id': 'fixture', 'authority_fingerprint': 'a' * 64,
                       'organizer_link_id': 'fixture', 'organizer_link_fingerprint': 'b' * 64}}
        dom = RenderedBody(raw_dom, {'url': page, 'representation': 'rendered_utf8',
            'sha256': hashlib.sha256(raw_dom).hexdigest(), 'capture': report})
        archives = {'dom': 'auxiliary/' + hashlib.sha256(dom).hexdigest(),
            'api': 'auxiliary/' + report['event']['sha256'], 'shell': 'auxiliary/' + hashlib.sha256(shell).hexdigest(),
            'script': 'auxiliary/' + hashlib.sha256(script).hexdigest()}
        record, _ = captured_event_record(descriptor, shell, script, dom, report,
                                           artifact['request']['permission'], capture, archives)
        self.assertEqual(len(record['observed_links']), 74)
        self.assertEqual(len({item['url'] for item in record['observed_links']}), 74)
        self.assertIsNone(record['contest_metadata']['notice_id'])
        # Simulate the event being originally configured before its second list was populated.
        earlier = {key: value for key, value in descriptor.items() if key != 'publication_pointers'}
        refreshed, _ = captured_event_record(earlier, shell, script, dom, report,
                                              artifact['request']['permission'], capture, archives)
        self.assertEqual(len(refreshed['observed_links']), 74)
        self.assertEqual(refreshed['listing_evidence']['auxiliary_proof']['discovered_publication_lists'][0]['pointer'], '/arquivosGabarito')

    def test_original_official_order_homologates_this_edition(self):
        artifact = json.loads((ROOT / 'ingestion-v2-c09-tce-homologation.json').read_text())
        raw = gzip.decompress(base64.b64decode(artifact['body']))
        self.assertEqual(hashlib.sha256(raw).hexdigest(), artifact['sha256'])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'order.pdf'
            path.write_bytes(raw)
            text = native_pdf_page(str(path), 1)['text']
        self.assertIn('Homologar o resultado definitivo', text)
        self.assertIn('01/2025', text)
        self.assertIn('TRIBUNAL DE CONTAS DO ESTADO DE MINAS GERAIS', text)
