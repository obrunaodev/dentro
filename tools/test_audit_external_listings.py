import unittest

from tools.audit_external_listings import compare


STATES = {'federais': 'NACIONAL', 'estado-x': 'XX', 'estado-y': 'YY'}
CATALOG = [{'id': 'c1', 'name': 'Órgão Exemplo'}, {'id': 'c2', 'name': 'Órgão Exemplo'}]


class NationalComparisonTest(unittest.TestCase):
    def test_pci_preserves_multiple_sections_and_ambiguous_parents(self):
        url = 'https://www.pciconcursos.com.br/noticias/aviso'
        card = f'<div class="da" data-url="{url}"><a href="{url}" title="Novo concurso">Orgao exemplo</a></div>'
        body = ''.join(f'<div class="ua" id="{uf}"></div>' + card.replace('class="da"', f'class="{style}"')
                       for uf, style in [('YY','na'),('XX','ea')])
        result = compare(body.encode(), 'pci', STATES, CATALOG)
        self.assertEqual(result['unique_articles'], 1)
        self.assertEqual(result['articles'][0], {'url': url, 'areas': ['XX', 'YY'],
                         'headline_screen': 'concurso_language', 'possible_catalog_ids': ['c1', 'c2']})

    def test_ache_ignores_highlight_copies_external_links_and_preserves_selections(self):
        url = 'https://www.acheconcursos.com.br/concursos-x/edital-123'
        link = f'<a href="{url}"><span class="titulo">Órgão Exemplos abre processo seletivo</span></a>'
        body = ('<h2>Destaques</h2><table class="tbl-conc">' + link + '</table>' +
                '<h2 id="estado-x">Estado X</h2><table class="tbl-conc">' +
                link + '<a href="https://www.acheconcursos.com.br/concurso-cidade">Guia da cidade</a>'
                '<a href="https://example.test/foo"><span class="titulo">Patrocinador</span></a></table>')
        result = compare(body.encode(), 'ache', STATES, CATALOG)
        self.assertEqual(result['articles'], [{'url': url, 'areas': ['XX'],
                         'headline_screen': 'selection_language', 'possible_catalog_ids': []}])

    def test_changed_index_is_visible(self):
        with self.assertRaisesRegex(ValueError, 'No recognized national listings'):
            compare(b'<div>Unexpected template</div>', 'pci', STATES, CATALOG)

    def test_mixed_article_remains_available_to_verify_both_openings(self):
        url = 'https://www.pciconcursos.com.br/noticias/editais'
        body = (f'<div class="ua" id="XX"></div><div data-url="{url}"><a href="{url}" '
                'title="Abre concurso e processo seletivo">Município</a></div>')
        self.assertEqual(compare(body.encode(), 'pci', STATES, CATALOG)['headline_counts'], {'mixed_language': 1})
