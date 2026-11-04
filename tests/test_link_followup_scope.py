import unittest
from datetime import date
from backend.collectors.catalog_scope import outside_catalog_window
from backend.collectors.documents import eligible_followup
from backend.collectors.document_html import DocumentHTML
from backend.collectors.authority import publisher_role, _publisher_permissions
from tests.collector_config import register_source


class FollowupScopeTest(unittest.TestCase):
    def setUp(self):
        self.root = 'https://publisher.example.org/concursos'
        self.source = register_source(self.root)['id']

    def test_old_compound_concurso_ancestors_are_rejected(self):
        for suffix in ('editais', 'provas-e-gabaritos', 'atos-de-nomeacao'):
            url = self.root + '/concurso-juiz-federal-substituto-2012/' + suffix
            self.assertTrue(outside_catalog_window(self.source, url, now=date(2026, 11, 1)))
            self.assertFalse(outside_catalog_window('history', url, now=date(2026, 11, 1)))

    def test_unrelated_official_content_does_not_become_concurso_work(self):
        for path, label in (('/institucional/premio/edital-premio', 'Edital'),
                            ('/congresso/comunicado', 'Comunicado'),
                            ('/acordos-de-cooperacao-tecnica/2025', '2025'),
                            ('/institucional/planejamento-estrategico/planejamentos-anteriores', 'Planejamentos Anteriores'),
                            ('/transparencia/planejamento/resultados-da-estrategia', 'Resultados da estratégia'),
                            ('/transparencia/relatorios/planejamento', 'Relatório de resultados'),
                            ('/contratacoes-publicas/resolucoes-atas-e-comunicados', 'Comunicados')):
            self.assertFalse(eligible_followup(self.source, self.root, 'https://publisher.example.org' + path, label, {}))
        self.assertTrue(eligible_followup(self.source, self.root, self.root + '/2026', '2026', {}))
        self.assertTrue(eligible_followup(self.source, self.root, self.root + '/arquivo?id=1', 'Edital 01/2026', {}))
        self.assertFalse(eligible_followup(self.source, 'https://publisher.example.org/transparencia/relatorios',
            'https://publisher.example.org/transparencia/relatorios/planejamento', 'Planejamento jurisdicional',
            {'title': 'Concursos', 'url': self.root}))

    def test_navigation_text_is_not_mistaken_for_document_body(self):
        parser = DocumentHTML()
        parser.feed('<nav><a href="/premio/edital">Edital prêmio</a><a href="/concursos">Concursos públicos</a></nav>'
                    '<main><h1>Concurso atual</h1><a href="/arquivo.pdf">Edital 2026</a></main>')
        self.assertNotIn('prêmio', ''.join(parser.parts))
        self.assertIn('Concurso atual', ''.join(parser.parts))
        self.assertEqual(parser.navigation_links, {0, 1})
        self.assertEqual(parser.labeled_links[1][1], 'Concursos públicos')

    def test_document_reader_does_not_expand_global_concurso_menu(self):
        import tempfile
        from unittest.mock import patch
        from backend.collectors.documents import read_document
        body = ('<nav><a href="/concursos-gerais">Concursos públicos</a>'
                '<a href="/politicas/reserva-em-concursos">Reserva em concursos públicos</a></nav>'
                '<main><h1>Concurso 2026</h1><a href="/edital-2026.pdf">Edital 2026</a>'
                '<a href="/concursos/2026/retificacao">Retificação do concurso</a></main>').encode()
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.documents.fetch', return_value=body):
            result = read_document(self.source, self.root + '/2026')
        urls = {item['url'] for item in result['linked_documents'] + result['related_pages']}
        self.assertNotIn('https://publisher.example.org/concursos-gerais', urls)
        self.assertNotIn('https://publisher.example.org/politicas/reserva-em-concursos', urls)
        self.assertIn('https://publisher.example.org/edital-2026.pdf', urls)
        self.assertIn(self.root + '/2026/retificacao', urls)

    def test_cached_permissions_invalidate_when_evidence_changes(self):
        roots = [(self.root, 'institution')]
        record = {'url': 'https://organizer.example.org/', 'role': 'organizer',
                  'discovered_from': self.root, 'evidence': 'Banca organizadora'}
        _publisher_permissions.cache_clear()
        self.assertEqual(publisher_role(record['url'], roots, [record]), 'organizer')
        self.assertEqual(publisher_role(record['url'], roots, [record]), 'organizer')
        self.assertEqual(_publisher_permissions.cache_info().hits, 1)
        self.assertIsNone(publisher_role(record['url'], roots, []))
        self.assertIsNone(publisher_role(record['url'], roots, [{**record, 'discovered_from': 'https://untrusted.example.org/'}]))
