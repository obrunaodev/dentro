import os
import tempfile
import unittest
from unittest.mock import patch

from backend.collectors.authority import publisher_role
from backend.collectors.documents import discovered_links, enrich_observation, permitted_url
from tests.collector_config import register_source


class SourceAuthorityTest(unittest.TestCase):
    def setUp(self):
        self.root = 'https://official.org.br/concurso/1'
        self.definition = register_source(self.root)
        self.source = self.definition['id']
        self.context = {'url': self.root, 'institution': 'Instituto de Pesquisa IPQ',
                        'title': 'Concurso IPQ 01/2026', 'source_authorities': []}

    def test_only_explicit_organizer_and_its_document_are_followed(self):
        bank = 'https://organizer.org.br/concurso/1'
        pdf = 'https://files.org.br/edital.pdf'
        _, banks, related = discovered_links(self.source, self.root, [
            (bank, 'Banca organizadora do concurso IPQ 01/2026'),
            ('https://news.org.br/concurso/1', 'Concurso IPQ 01/2026'),
            ('https://www.youtube.com/watch?v=1', 'Banca organizadora'),
            ('https://www.instagram.com/ipq', 'Edital do concurso')], self.context)
        self.assertEqual([item['url'] for item in banks], [bank])
        self.assertEqual([item['url'] for item in related], [bank])
        documents, _, _ = discovered_links(self.source, bank, [(pdf, 'Edital IPQ 01/2026')], self.context)
        self.assertEqual([item['url'] for item in documents], [pdf])
        self.assertTrue(permitted_url(self.source, pdf, context=self.context))
        self.assertFalse(permitted_url(self.source, 'https://files.org.br/unrelated.pdf', context=self.context))
        self.assertFalse(permitted_url(self.source, 'https://news.org.br/concurso/1', self.root))

    def test_gazette_does_not_authorize_a_random_external_pdf(self):
        source = register_source('https://gazette.org.br/', role='gazette')['id']
        context = {'url': 'https://gazette.org.br/act', 'institution': 'Instituto de Pesquisa IPQ',
                   'act_isolated': True, 'source_authorities': []}
        documents, banks, related = discovered_links(source, context['url'], [
            ('https://ipq.org.br/concurso', 'Site oficial do Instituto de Pesquisa IPQ'),
            ('https://news.org.br/edital.pdf', 'Edital IPQ')], context)
        self.assertEqual(documents, [])
        self.assertEqual(banks, [])
        self.assertEqual([item['url'] for item in related], ['https://ipq.org.br/concurso'])

    def test_explicit_execution_responsibility_identifies_the_organizer(self):
        bank = 'https://organizer.org.br/concurso/1'
        _, banks, _ = discovered_links(self.source, self.root,
            [(bank, 'A execução deste concurso é de responsabilidade do Instituto Organizador.')], self.context)
        self.assertEqual([item['url'] for item in banks], [bank])

    def test_compound_institution_acronym_matches_its_exact_official_host_label(self):
        source = register_source('https://gazette.org.br/', role='gazette')['id']
        context = {'url': 'https://gazette.org.br/act', 'institution': 'Instituto de Pesquisa (IPQ-AA)',
                   'act_isolated': True, 'source_authorities': []}
        _, _, related = discovered_links(source, context['url'],
            [('https://ipqaa.org.br/concursos', 'Site oficial')], context)
        self.assertEqual([item['url'] for item in related], ['https://ipqaa.org.br/concursos'])

    def test_missing_institution_does_not_crash_or_authorize_unrelated_publishers(self):
        bank = 'https://organizer.org.br/concurso/1'
        context = {**self.context, 'institution': None}
        _, banks, related = discovered_links(self.source, self.root, [
            (bank, 'Banca organizadora do concurso'),
            ('https://news.org.br/concurso', 'Site oficial do Instituto de Pesquisa IPQ')], context)
        self.assertEqual([item['url'] for item in banks], [bank])
        self.assertEqual([item['url'] for item in related], [bank])

    def test_old_social_cursor_is_removed_before_network_requests(self):
        bad = 'https://www.instagram.com/concurso'
        cursor = {'pending': [bad], 'visited': [self.root], 'inventory': [], 'banks': [],
                  'origins': {bad: self.root}}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory}), \
                patch('backend.collectors.documents.fetch') as network:
            result = enrich_observation(self.source, self.context, discovery_cursor=cursor)
        network.assert_not_called()
        self.assertIsNone(result['discovery_cursor'])

    def test_unapproved_legacy_link_without_origin_does_not_block_valid_pending_work(self):
        allowed = 'https://official.org.br/concurso/1/edital'
        cursor = {'pending': ['https://news.org.br/concurso', allowed],
                  'visited': [self.root], 'inventory': [], 'banks': []}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory}), \
                patch('backend.collectors.documents.fetch', return_value=b'<main>Concurso IPQ 01/2026.</main>') as network:
            result = enrich_observation(self.source, self.context, discovery_cursor=cursor)
        self.assertEqual([call.args[0] for call in network.call_args_list], [allowed])
        self.assertIsNone(result['discovery_cursor'])

    def test_forged_unanchored_authority_and_social_allowlists_are_rejected(self):
        record = {'url': 'https://news.org.br/', 'role': 'organizer',
                  'discovered_from': 'https://untrusted.org.br/', 'evidence': 'Banca organizadora'}
        self.assertIsNone(publisher_role(record['url'], [(self.root, 'institution')], [record]))
        self.assertIsNone(publisher_role('https://youtube.com/', [('https://youtube.com/', 'institution')], []))
