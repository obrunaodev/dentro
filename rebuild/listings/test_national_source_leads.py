"""Check exact municipal scope and evidence boundaries for nationwide registry leads."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from rebuild.listings.national_source_leads import institution_candidates, publisher_candidates
from rebuild.listings.range_http import Response
from rebuild.listings.source_sigpub import qualify


class NationalSourceTests(TestCase):
    def test_directory_leads_follow_branch_and_exclude_invalid_scopes(self):
        scopes = institution_candidates('municipal:legislative:22:2203271')
        self.assertEqual(scopes[0]['authority'], 'Câmara Municipal de Curral Novo do Piauí')
        self.assertTrue(scopes[0]['directory_url'].startswith('https://sigi.interlegis.leg.br/'))
        self.assertEqual(institution_candidates('municipal:judiciary:22:2203271'), [])
        self.assertEqual(institution_candidates('municipal:executive:53:5300108'), [])
        self.assertTrue(all(r['branch'] == 'executive' for r in publisher_candidates('municipal:executive:31:3100203')))

    def test_shared_publisher_requires_exact_scope_date_and_original(self):
        root = 'https://www.diariomunicipal.com.br/example/pesquisar'
        route = {'search_url': root, 'entity_id': '78', 'label': 'Prefeitura de Exemplo'}
        card = '''<li class="materia-card"><h2><a href="/example/materia/12345678">Publicação</a></h2>
        <span class="materia-card__entidade">Prefeitura de Exemplo</span>
        <dl><div><dt>Circulação</dt><dd>22/11/2026</dd></div></dl></li>'''
        with TemporaryDirectory() as folder:
            def verify(html, original=b'<p class="materia">Texto do ato</p>'):
                def fetch(url, _deadline):
                    if '/materia/' in url:
                        return Response(url, original, 200, {})
                    self.assertIn('busca_avancada%5Bentidade%5D=78', url)
                    return Response(url, html.encode(), 200, {})
                return qualify(route, date(2026, 11, 24), Path(folder), 100, fetch)

            self.assertEqual(verify(card)[1]['verification'], 'sigpub_entity_and_dated_article')
            with self.assertRaisesRegex(ValueError, 'no verified dated result'):
                verify(card.replace('Prefeitura de Exemplo', 'Câmara Municipal de Exemplo'))
            with self.assertRaisesRegex(ValueError, 'no verified dated result'):
                verify(card.replace('22/11/2026', '22/09/2026'))
            with self.assertRaisesRegex(ValueError, 'body unverified'):
                verify(card, b'<h1>Portal indisponivel</h1>')

    def test_gazette_witness_requires_explicit_index_attribution(self):
        from rebuild.listings.source_gazette_witness import names_from_index

        text = ('PREFEITURA MUNICIPAL DE EXEMPLO ................ 9\n'
                'AVISO SOBRE A PREFEITURA MUNICIPAL DE OUTRA CIDADE ..... 10\n'
                'CÂMARA MUNICIPAL DE EXEMPLO .................. 12')
        self.assertEqual(names_from_index(text), {('prefeitura municipal de exemplo', 9),
                                                 ('camara municipal de exemplo', 12)})
