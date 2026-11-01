import base64
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from tests.collector_config import register_source
from backend.collectors.sources import collect

PDF_EXTRACTOR = shutil.which('pdftotext') or importlib.util.find_spec('pypdf')


class PendingCollectionTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        environment = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': self.directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.parent = 'https://prefeitura.pbh.gov.br/oportunidades-de-trabalho/concurso-antigo'
        self.source = register_source(self.parent, config={'include_root':False})['id']
        self.child = self.parent + '/comunicados'
        self.item = {'url': self.parent, 'title': 'Concurso original', 'institution': 'Órgão original',
                     'published_at': '2026-01-01', 'excerpt': 'Old snippet must not establish fresh facts'}
        self.cursor = {'pending': [self.child], 'visited': [self.parent], 'inventory': [], 'banks': []}
        self.listing = b'<html>Concurso P\xc3\xbablico: sem novos concursos nesta listagem</html>'

    def test_disappeared_parent_drains_saved_child_without_refetching_parent(self):
        with patch('backend.collectors.sources.fetch', return_value=self.listing), patch('backend.collectors.documents.fetch', return_value=b'<main>Comunicado oficial arquivado</main>') as fetch:
            result = collect(self.source, pending_observations=[self.item], discovery_cursors={self.parent: self.cursor})
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [self.child])
        retained = result['observations'][0]
        self.assertTrue(retained['retained_pending'])
        self.assertEqual(retained['title'], 'Concurso original')
        self.assertEqual(retained['institution'], 'Órgão original')
        self.assertEqual(retained['excerpt'], '')
        self.assertEqual(result['retained_pending_batch']['remaining'], 0)
        self.assertTrue(result['sweep_complete'])

    def test_force_refresh_rechecks_current_listing_and_preserves_absent_validated_queue(self):
        with patch('backend.collectors.sources.fetch', return_value=self.listing), patch('backend.collectors.documents.fetch', return_value=b'<main>Comunicado oficial</main>') as fetch:
            result = collect(self.source, force_refresh=True, pending_observations=[self.item],
                             discovery_cursors={self.parent: self.cursor})
        self.assertEqual(fetch.call_args.args[0], self.child)
        self.assertTrue(result['observations'][0]['retained_pending'])

    def test_failed_current_listing_does_not_block_saved_child_progress(self):
        failure = HTTPError('https://prefeitura.pbh.gov.br/', 503, 'Unavailable', {}, None)
        with patch('backend.collectors.sources.fetch', side_effect=failure), patch('backend.collectors.documents.fetch', return_value=b'<main>Comunicado oficial</main>'):
            result = collect(self.source, document_offset=7, pending_observations=[self.item],
                             discovery_cursors={self.parent: self.cursor})
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['listing_status'], 'failed')
        self.assertEqual(result['document_batch']['next_offset'], 7)
        self.assertEqual(result['retained_pending_batch']['remaining'], 0)
        self.assertFalse(result['sweep_complete'])

    def test_deferred_parent_does_not_starve_another_runnable_parent(self):
        second = {**self.item, 'url': self.parent + '-2'}
        other_child = second['url'] + '/comunicados'
        cursors = {self.parent: self.cursor, second['url']: {**self.cursor, 'pending': [other_child]}}
        retries = {self.child: '2099-01-01T00:00:00+00:00'}
        with patch('backend.collectors.sources.fetch', return_value=self.listing), patch('backend.collectors.documents.fetch', return_value=b'<main>Comunicado oficial</main>') as fetch:
            result = collect(self.source, pending_observations=[self.item, second], discovery_cursors=cursors,
                             document_retry_after=retries)
        self.assertEqual(fetch.call_args.args[0], other_child)
        self.assertEqual(result['retained_pending_batch']['processed'], 1)
        self.assertEqual(result['retained_pending_batch']['remaining'], 1)
        self.assertEqual(result['retained_pending_batch']['deferred_parent_urls'], [self.parent])

    def test_all_deferred_queues_report_their_next_retry_without_requests(self):
        retry = '2099-01-01T00:00:00+00:00'
        with patch('backend.collectors.sources.fetch', return_value=self.listing), patch('backend.collectors.documents.fetch') as fetch:
            result = collect(self.source, pending_observations=[self.item], discovery_cursors={self.parent: self.cursor},
                             document_retry_after={self.child: retry})
        fetch.assert_not_called()
        batch = result['retained_pending_batch']
        self.assertTrue(batch['all_deferred'])
        self.assertTrue(batch['normal_sweep_complete'])
        self.assertEqual(batch['next_retry_at'], retry)
        self.assertFalse(result['sweep_complete'])

    @unittest.skipUnless(PDF_EXTRACTOR, 'PDF extractor unavailable')
    def test_linked_tail_resumes_from_saved_inventory_after_parent_disappears(self):
        inventory = [{'url': f'https://prefeitura.pbh.gov.br/edital-{index}.pdf', 'label': 'Edital',
                      'kind': 'edital', 'discovered_from': self.parent} for index in range(9)]
        item = {**self.item, 'document_inventory': inventory}
        pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()
        with patch('backend.collectors.sources.fetch', return_value=self.listing), patch('backend.collectors.documents.fetch', return_value=pdf) as fetch:
            result = collect(self.source, pending_observations=[item], linked_document_offsets={self.parent: 8})
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [inventory[-1]['url']])
        self.assertEqual(result['observations'][0]['linked_document_batch']['next_offset'], 0)
        self.assertEqual(result['retained_pending_batch']['remaining'], 0)

    @unittest.skipUnless(PDF_EXTRACTOR, 'PDF extractor unavailable')
    def test_retry_only_final_pdf_is_fetched_directly_with_its_original_kind(self):
        url = 'https://prefeitura.pbh.gov.br/edital-final.pdf'
        item = {**self.item, 'pending_retry_urls': [url], 'document_inventory': [
            {'url': url, 'label': 'Edital', 'kind': 'edital', 'discovered_from': self.parent}]}
        pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()
        with patch('backend.collectors.sources.fetch', return_value=self.listing), patch('backend.collectors.documents.fetch', return_value=pdf) as fetch:
            result = collect(self.source, pending_observations=[item])
        self.assertEqual(fetch.call_args.args[0], url)
        document = result['observations'][0]['documents'][0]
        self.assertEqual(document['kind'], 'edital')
        self.assertEqual(result['retained_pending_batch']['remaining'], 0)

    def test_configured_api_drains_a_saved_organizer_queue_outside_current_dates(self):
        parent = 'https://dom-web.pbh.gov.br/visualizacao/edicao/1'
        child = 'https://conhecimento.fgv.br/concursos/trt24'
        item = {**self.item, 'url': parent, 'document_url': 'https://api-dom.pbh.gov.br/api/v1/documentos/old'}
        cursor = {'pending': [child], 'visited': [item['document_url']], 'inventory': [], 'banks': [],
                  'origins': {child: item['document_url']},
                  'source_authorities': [{'url': child, 'role': 'organizer',
                      'discovered_from': item['document_url'], 'evidence': 'Banca organizadora (test fixture)'}]}
        source = register_source(parent, allowed_hosts=['dom-web.pbh.gov.br','api-dom.pbh.gov.br'], adapter='json', config={'items_path':'data', 'fields':{'title':'title','url':'url'}})['id']
        with patch('backend.collectors.sources.fetch', return_value=json.dumps({'success': True, 'data': []}).encode()), patch('backend.collectors.documents.fetch', return_value=b'<main>Public bank page</main>') as fetch:
            result = collect(source, pending_observations=[item], discovery_cursors={parent: cursor})
        self.assertEqual(fetch.call_args.args[0], child)
        self.assertTrue(result['observations'][0]['retained_pending'])
        self.assertEqual(result['retained_pending_batch']['remaining'], 0)

    @unittest.skipUnless(PDF_EXTRACTOR, 'PDF extractor unavailable')
    def test_retry_only_parent_uses_its_configured_document_url(self):
        parent = 'https://publisher.org.br/edition/10'
        url = 'https://publisher.org.br/files/10.pdf'
        source = register_source(parent, config={'include_root':False})['id']
        item = {**self.item, 'url':parent, 'document_url':url, 'pending_retry_urls':[url]}
        pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()
        with patch('backend.collectors.sources.fetch', return_value=b'<main>No editions</main>'), patch('backend.collectors.documents.fetch', return_value=pdf) as fetch:
            result = collect(source, pending_observations=[item])
        self.assertEqual(fetch.call_args.args[0], url)
        self.assertEqual(result['retained_pending_batch']['remaining'], 0)


if __name__ == '__main__':
    unittest.main()
