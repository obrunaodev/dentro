import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from tests.collector_config import register_source
from backend.collectors.registry import register_history_target

from backend.collectors.catalog_scope import BRAZIL, outside_catalog_window
from backend.collectors.documents import enrich_observation, read_document
from backend.collectors.sources import enrich_batch


class CatalogCollectionScopeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.archive = Path(directory.name)
        environment = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.root = 'https://www.cmbh.mg.gov.br/transparencia/concursos'
        definition=register_source(self.root)
        self.source=definition['id']
        self.history_source=register_history_target(definition,definition['research_context'])
        self.old = self.root + '/2004'
        self.old_pdf = ('https://www.cmbh.mg.gov.br/sites/default/files/pagina-basica/2017/12/'
                        'edital_de_concurso_publico_no_01_2004.pdf')

    def test_explicit_old_edition_labels_and_paths_are_outside_general_discovery(self):
        for url, label in ((self.old, 'Concurso de 2004'), (self.old_pdf, 'Edital'),
                           (self.root + '/concurso-2017/editais', ''),
                           (self.root + '/arquivo?id=1', 'EDITAL 01/2019 DE ABERTURA'),
                           (self.root + '/prova-ti-2019.pdf', 'Prova de TI'),
                           (self.root + '/EditaldeAberturadoConcursoPublicoTRF2011.pdf', 'PDF')):
            with self.subTest(url=url):
                self.assertTrue(outside_catalog_window(self.source, url, label, now=date(2026, 10, 31)))
                self.assertFalse(outside_catalog_window('history', url, label, now=date(2026, 10, 31)))

    def test_boundary_year_unknown_and_current_links_are_kept_to_learn_exact_dates(self):
        targets = ((self.root + '/concurso-2021', 'Concurso de 2021'),
                   (self.root + '/concurso-2026', 'Concurso de 2026'),
                   (self.root + '/files/a7f9.pdf', 'Edital'),
                   ('https://www.cmbh.mg.gov.br/sites/default/files/2017/12/edital.pdf', 'Edital'),
                   (self.root + '/concurso-2019', 'Novo concurso 2026; comparação com edital 2019'))
        for url, label in targets:
            with self.subTest(url=url):
                self.assertFalse(outside_catalog_window(self.source, url, label, now=date(2026, 10, 31)))

    def test_new_diary_acts_and_amendments_that_cite_old_editais_are_never_dropped(self):
        gazette = register_source('https://www.in.gov.br/', role='gazette')['id']
        self.assertFalse(outside_catalog_window(gazette, 'https://www.in.gov.br/web/dou/-/edital-01-2019-123',
                                                'EDITAL 01/2019', now=date(2026, 10, 31)))
        for label in ('Retificação do edital 01/2019', 'Resultado final do concurso 2019',
                      'Homologação do concurso 2019', 'Portaria de autorização do concurso 2019'):
            with self.subTest(label=label):
                self.assertFalse(outside_catalog_window(self.source, self.old_pdf, label, now=date(2026, 10, 31)))
        self.assertFalse(outside_catalog_window(self.source, self.old_pdf, 'Cronograma', 'amendment',
                                                now=date(2026, 10, 31)))

    def test_general_listing_keeps_old_identity_but_never_fetches_old_target(self):
        observations = [{'url': self.old, 'title': 'Concurso de 2004'},
                        {'url': self.root, 'title': 'Concursos públicos'}]
        with patch('backend.collectors.documents.fetch', return_value=b'<main>Concursos atuais</main>') as download:
            batch = enrich_batch(self.source, observations, 0, 3)
        self.assertEqual([call.args[0] for call in download.call_args_list], [self.root])
        self.assertEqual(batch['total_candidates'], 1)
        self.assertEqual(observations[0]['url'], self.old)
        self.assertEqual(observations[0]['scope_excluded'], 'before_catalog_window')
        self.assertEqual(observations[0]['linked_document_batch']['next_offset'], 0)
        self.assertIsNone(observations[0]['discovery_cursor'])

    def test_direct_old_general_observation_is_not_fetched_but_subscribed_history_is(self):
        observation = {'url': self.old, 'title': 'Concurso de 2004'}
        with patch('backend.collectors.documents.fetch', return_value=b'<main>Edital de concurso publico</main>') as download:
            excluded = enrich_observation(self.source, observation)
            download.assert_not_called()
            history = enrich_observation(self.history_source, observation)
        self.assertEqual(excluded['documents'], [])
        self.assertEqual(history['documents'][0]['url'], self.old)
        download.assert_called_once_with(self.old, timeout=10, limit=5 * 1024 * 1024)

    def test_archived_listing_preserves_old_link_bytes_without_queueing_old_content(self):
        current = self.root + '/2026'
        body = (f'<main><a href="{self.old}">Concurso de 2004</a>'
                f'<a href="{self.old_pdf}">Edital do Concurso 01/2004</a>'
                f'<a href="{current}">Concurso de 2026</a></main>').encode()
        with patch('backend.collectors.documents.fetch', return_value=body):
            general = read_document(self.source, self.root)
            history = read_document(self.history_source, self.root)
        self.assertEqual([item['url'] for item in general['related_pages']], [current])
        self.assertEqual(general['linked_documents'], [])
        self.assertIn(self.old, [item['url'] for item in history['related_pages']])
        self.assertEqual([item['url'] for item in history['linked_documents']], [self.old_pdf])
        self.assertEqual((self.archive / general['archive_key']).read_bytes(), body)

    def test_old_resumed_html_and_pdf_inventory_are_drained_without_download(self):
        cursor = {'pending': [self.old], 'visited': [self.root], 'banks': [], 'inventory': [
            {'url': self.old_pdf, 'label': 'Edital 01/2004', 'kind': 'edital', 'discovered_from': self.root}]}
        with patch('backend.collectors.documents.fetch') as download:
            result = enrich_observation(self.source, {'url': self.root, 'title': 'Concursos'}, discovery_cursor=cursor)
        download.assert_not_called()
        self.assertEqual(result['documents'], [])
        self.assertEqual(result['document_inventory'], [])
        self.assertIsNone(result['discovery_cursor'])
        self.assertEqual(result['linked_document_batch']['next_offset'], 0)

    def test_current_boundary_and_unknown_resumed_links_are_still_fetched(self):
        year = datetime.now(BRAZIL).year - 5
        targets = [self.root + f'/concurso-{year}', self.root + '/files/a7f9.pdf']
        inventory = [{'url': targets[1], 'label': 'Edital', 'kind': 'edital', 'discovered_from': self.root}]
        cursor = {'pending': [targets[0]], 'visited': [self.root], 'inventory': inventory, 'banks': []}
        bodies = {targets[0]: b'<main>Concurso publico</main>', targets[1]: b'%PDF-1.4'}
        pages = [{'page': 1, 'text': f'EDITAL 01/{year} DE ABERTURA DE INSCRIÇÕES'}]
        with patch('backend.collectors.documents.fetch', side_effect=lambda url, **kwargs: bodies[url]) as download, \
                patch('backend.collectors.documents.extract_pdf', return_value=('extracted', pages)):
            result = enrich_observation(self.source, {'url': self.root, 'title': 'Concursos'}, discovery_cursor=cursor)
        self.assertEqual([call.args[0] for call in download.call_args_list], targets)
        self.assertEqual(len(result['documents']), 2)

    def test_collection_scope_validates_its_public_inputs(self):
        with self.assertRaises(ValueError):
            outside_catalog_window(self.source, None)
        with self.assertRaises(ValueError):
            outside_catalog_window(self.source, self.root, now='2026-10-31')


if __name__ == '__main__':
    unittest.main()
