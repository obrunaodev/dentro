"""Regression checks for register discovery, original publication dates and scoped allocations."""

from datetime import date
from unittest import TestCase

from rebuild.listings.authorization_allocations import authorized_roles
from rebuild.listings.range_authority_index import scan_index
from rebuild.listings.range_http import Response
from rebuild.listings.test_range_dou_authorizations import ARTICLE, TITLE, article


class IndexTests(TestCase):
    def setUp(self):
        self.root = 'https://authority.gov.br/legislation'
        self.year = self.root + '/2026'
        self.index = self.year + '/regulations'
        self.index_html = (f'<div id="parent-fieldname-text"><p><a href="{ARTICLE}">{TITLE}</a></p>'
                           '<p>Autoriza a realização de concurso público.</p>'
                           '<p><a href="https://other.example/1">Nomeação</a></p>'
                           '<p>Autoriza o provimento de candidatos já aprovados.</p></div>')

    def scan(self, index=None, original=None, *, additional=None, start=date(2026,11,8)):
        def link(caption,url):
            return f'<div id="content-core"><a href="{url}">{caption}</a></div>'.encode()
        pages = {self.root:link('2026', self.year), self.year:link('Portarias', self.index),
                 self.index:(index or self.index_html).encode(), ARTICLE:original or article()}
        pages.update(additional or {})
        self.requests = []
        def network(url,**options):
            self.requests.append((url, options.get('parent')))
            if isinstance(pages[url], Response):
                return pages[url]
            return Response(url,pages[url],200,{'content-type':'text/html'})
        return scan_index(self.root,(start,date(2026,11,9)),network,{'index_caption':'Portarias'})

    def test_old_original_found_from_current_index_and_appointment_ignored(self):
        result = self.scan()
        self.assertEqual(result['gaps'],[])
        row, = result['gazette_rechecks']
        self.assertEqual((row['date'],row['edition'],row['section'],row['url']),('2026-07-03','123-F','1 - Extra F',ARTICLE))
        self.assertEqual(len(row['document_digest']),64)

    def test_missing_archive_year_preserves_healthy_year_evidence(self):
        result = self.scan(start=date(2025,11,9))
        self.assertEqual([row['url'] for row in result['gazette_rechecks']], [ARTICLE])
        self.assertEqual([gap['year'] for gap in result['gaps']], [2025])

    def test_original_repeated_across_yearly_indexes_is_checked_once(self):
        older = self.root + '/2025'
        archive = older + '/regulations'
        additional = {
            self.root: (f'<div id="content-core"><a href="{older}">2025</a>'
                        f'<a href="{self.year}">2026</a></div>').encode(),
            older: f'<div id="content-core"><a href="{archive}">Portarias</a></div>'.encode(),
            archive: self.index_html.encode(),
        }
        result = self.scan(additional=additional, start=date(2025,11,9))
        self.assertEqual(result['gaps'], [])
        self.assertEqual([row['url'] for row in result['gazette_rechecks']], [ARTICLE])
        self.assertEqual(sum(url == ARTICLE for url, _ in self.requests), 1)

    def test_listing_alone_cannot_prove_an_authorization(self):
        result = self.scan(original=article('Autoriza a nomeação de candidatos aprovados.'))
        self.assertEqual(result['gazette_rechecks'],[])
        self.assertTrue(result['gaps'])
        wrong_host = self.scan(index=self.index_html.replace(ARTICLE,'https://other.example/not-an-act'))
        self.assertEqual(wrong_host['gazette_rechecks'],[])
        self.assertEqual(wrong_host['gaps'][0]['reason'],'authorization_index_original_source_unqualified')

    def test_localized_original_must_match_the_same_canonical_article_and_printed_locator(self):
        localized = ARTICLE.replace('/web/', '/en/web/')
        index = self.index_html.replace(ARTICLE, localized)
        local_body = b'<!-- localized navigation -->' + article()
        result = self.scan(index=index, additional={localized:local_body})
        row, = result['gazette_rechecks']
        self.assertEqual(result['gaps'], [])
        self.assertEqual((row['url'], row['page'], row['indexed_originals'][0]['url']), (ARTICLE, '11', localized))
        self.assertNotEqual(row['sha256'], row['indexed_originals'][0]['sha256'])
        self.assertEqual(self.requests[-2:], [(localized,self.index),(ARTICLE,localized)])
        for original in (article().replace(b'Esta Portaria', b'Outra Portaria'),
                         article().replace(b'gina: 11', b'gina: 12').replace(b'pagina=11', b'pagina=12')):
            with self.subTest():
                rejected = self.scan(index=index, original=original, additional={localized:local_body})
                self.assertEqual(rejected['gazette_rechecks'], [])
                self.assertIn('differs from its canonical publication', rejected['gaps'][0]['reason'])
        moved = Response(ARTICLE, article(), 200, {'content-type':'text/html'})
        self.assertFalse(self.scan(index=index, additional={localized:moved})['gazette_rechecks'])

    def test_one_publication_id_cannot_name_competing_slugs_or_labels(self):
        localized = ARTICLE.replace('/web/', '/en/web/')
        heading = f'<p><a href="{localized}">{TITLE}</a></p><p>Autoriza a realização de concurso público.</p>'
        for variant in (heading.replace('portaria-mgi-', 'portaria-diferente-'), heading.replace(TITLE, 'Outro título')):
            rejected = self.scan(index=self.index_html.replace('</div>',variant+'</div>'))
            self.assertEqual(rejected['gazette_rechecks'], [])
            self.assertIn('Conflicting originals', rejected['gaps'][0]['reason'])
        valid = self.scan(index=self.index_html.replace('</div>',heading+'</div>'), additional={localized:article()})
        self.assertEqual(len(valid['gazette_rechecks']), 1)
        for url in (localized.replace('www.in.gov.br', 'www.in.gov.br.other.example'),
                    localized.replace('/en/', '/unknown/'), localized + '?p=1', localized + '#fragment'):
            with self.subTest(url=url):
                rejected = self.scan(index=self.index_html.replace(ARTICLE, url))
                self.assertEqual(rejected['gazette_rechecks'], [])
                self.assertEqual(rejected['gaps'][0]['reason'], 'authorization_index_original_source_unqualified')


class AllocationTests(TestCase):
    def test_balanced_table_is_role_specific_and_handles_colspans(self):
        table = ('<p>ANEXO</p><table><tr><td>Cargo</td><td>Escolaridade</td><td>Total de Vagas</td></tr>'
                 '<tr><td>Programador</td><td>NS</td><td>10</td></tr><tr><td>Auditor</td><td>NS</td><td>12</td></tr>'
                 '<tr><td colspan="2">TOTAL</td><td>22</td></tr></table>').encode()
        raw = article().replace(b'</div>\n  <div class="informacao',table+b'</div>\n  <div class="informacao')
        self.assertEqual(authorized_roles(raw),[{'title':'Programador','vacancies':10},{'title':'Auditor','vacancies':12}])
        for invalid in (raw.replace(b'>22<',b'>11<'), raw.replace(b'colspan="2"',b'rowspan="2"'),article()+table):
            self.assertEqual(authorized_roles(invalid),[])
