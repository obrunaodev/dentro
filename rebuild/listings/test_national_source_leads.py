"""Check exact municipal scope and evidence boundaries for nationwide registry leads."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from rebuild.listings.national_source_leads import institution_candidates, publisher_candidates
from rebuild.listings.range_http import Response
from rebuild.listings.source_sigpub import browse, original_text, qualify


class NationalSourceTests(TestCase):
    def test_large_sigpub_annex_retains_all_visible_article_text(self):
        url = 'https://www.diariomunicipal.com.br/example/materia/12345678'
        raw = (b'<div>Site navigation</div><div class="materia"><table>'
               + b'<tr><td>Row data</td></tr>' * 25000
               + b'</table><script>hidden</script><div>Last table entry</div></div>')
        text = original_text(Response(url, raw, 200, {}), url)
        self.assertEqual(text.count('Row data'), 25000)
        self.assertTrue(text.endswith('Last table entry'))
        self.assertNotIn('Site navigation', text)
        self.assertNotIn('hidden', text)

    def test_gazette_accepts_new_advertised_edition_from_same_publisher(self):
        from rebuild.listings.source_gazette_witness import qualify as qualify_gazette

        root = 'https://example.gov.br/'
        route = {'search_url': root, 'edition_url': 'https://publisher.example.org/upload/old.pdf',
                 'label': 'Prefeitura Municipal de Exemplo'}
        original = 'https://publisher.example.org/upload/new.pdf'
        html = (f'<a href="{original}">Nova edição</a>'
                '<a href="https://unrelated.example.org/upload/file.pdf">Outro</a>').encode()

        def fetch(url, deadline):
            self.assertIn(url, (root, original))
            return Response(url, html if url == root else b'%PDF-test', 200, {})

        pages = ['24 de novembro de 2026\nPrefeitura Municipal de Exemplo ......... 2', 'Original']
        with TemporaryDirectory() as folder, patch(
                'rebuild.listings.source_gazette_witness._pdf_text', return_value=pages):
            _, proof = qualify_gazette(route, date(2026, 11, 24), Path(folder), 100, fetch)
        self.assertEqual(proof['original_url'], original)

    def test_qualification_checks_previous_window_when_recent_listing_is_empty(self):
        root = 'https://www.diariomunicipal.com.br/example/pesquisar'
        route = {'search_url': root, 'entity_id': '78', 'label': 'Prefeitura de Exemplo'}
        card = ('<li class="materia-card"><a href="/example/materia/12345678">Ato</a>'
                '<span class="materia-card__entidade">Prefeitura de Exemplo</span>'
                '<dl><div><dt>Circulação</dt><dd>01/10/2026</dd></div></dl></li>').encode()
        def fetch(url, deadline):
            if '/materia/' in url:
                return Response(url, b'<p class="materia">Original</p>', 200, {})
            return Response(url, card if '2026-10-24' in url else b'<p>Sem resultados</p>', 200, {})
        with TemporaryDirectory() as folder:
            _, proof = qualify(route, date(2026, 11, 24), Path(folder), 100, fetch)
        self.assertEqual(proof['sample_through'], '2026-10-24')

    def test_qualification_checks_another_original_after_a_failed_sample(self):
        root = 'https://www.diariomunicipal.com.br/example/pesquisar'
        route = {'search_url': root, 'entity_id': '78', 'label': 'Prefeitura de Exemplo'}
        card = ('<li class="materia-card"><a href="/example/materia/{id}">Ato</a>'
                '<span class="materia-card__entidade">Prefeitura de Exemplo</span>'
                '<dl><div><dt>Circulação</dt><dd>22/11/2026</dd></div></dl></li>')
        listing = ''.join(card.format(id=key) for key in ('00000001', '00000002')).encode()
        def fetch(url, deadline):
            if url.endswith('00000001'):
                return Response(url, b'', 503, {})
            if url.endswith('00000002'):
                return Response(url, b'<p class="materia">Texto original</p>', 200, {})
            return Response(url, listing, 200, {})
        with TemporaryDirectory() as folder:
            _, proof = qualify(route, date(2026, 11, 24), Path(folder), 100, fetch)
        self.assertTrue(proof['original_url'].endswith('00000002'))

    def test_sigpub_continuation_keeps_entity_and_dates(self):
        route = {'search_url': 'https://www.diariomunicipal.com.br/example/pesquisar',
                 'entity_id': '78', 'label': 'Prefeitura de Exemplo'}
        day = date(2026, 11, 22)
        with TemporaryDirectory() as folder:
            def fetch(url, _deadline):
                link = url.removesuffix('=1') + '=2'
                html = (f'<a rel="next" href="{link.replace("&", "&amp;")}">Próxima</a>'
                        if url.endswith('=1') else '<h1>Resultados</h1>')
                return Response(url, html.encode(), 200, {})

            first = browse(route, day, day, Path(folder), 100, fetch, limit=1)
            self.assertEqual(first['next_page'], 2)
            final = browse(route, day, day, Path(folder), 100, fetch, start=2)
            self.assertIsNone(final['next_page'])
            self.assertNotEqual(first['listings'], final['listings'])

            def wrong_entity(url, deadline):
                response = fetch(url, deadline)
                return Response(url, response.raw.replace(b'%5D=78', b'%5D=79'), 200, {})

            with self.assertRaisesRegex(ValueError, 'outside the exact'):
                browse(route, day, day, Path(folder), 100, wrong_entity)

    def test_directory_leads_follow_branch_and_exclude_invalid_scopes(self):
        scopes = institution_candidates('municipal:legislative:22:2203271')
        self.assertEqual(scopes[0]['authority'], 'Câmara Municipal de Curral Novo do Piauí')
        self.assertTrue(scopes[0]['directory_url'].startswith('https://sigi.interlegis.leg.br/'))
        self.assertEqual(institution_candidates('municipal:judiciary:22:2203271'), [])
        self.assertEqual(institution_candidates('municipal:executive:53:5300108'), [])
        self.assertTrue(all(r['branch'] == 'executive' for r in publisher_candidates('municipal:executive:31:3100203')))

    def test_historical_witness_does_not_enter_operational_publisher_candidates(self):
        self.assertEqual(publisher_candidates('municipal:executive:29:2932408'), [])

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
                verify(card.replace('22/11/2026', '22/07/2026'))
            with self.assertRaisesRegex(ValueError, 'body unverified'):
                verify(card, b'<h1>Portal indisponivel</h1>')

    def test_gazette_witness_requires_explicit_index_attribution(self):
        from rebuild.listings.source_gazette_witness import names_from_index

        text = ('PREFEITURA MUNICIPAL DE EXEMPLO ................ 9\n'
                'AVISO SOBRE A PREFEITURA MUNICIPAL DE OUTRA CIDADE ..... 10\n'
                'CÂMARA MUNICIPAL DE EXEMPLO .................. 12')
        self.assertEqual(names_from_index(text), {('prefeitura municipal de exemplo', 9),
                                                 ('camara municipal de exemplo', 12)})
