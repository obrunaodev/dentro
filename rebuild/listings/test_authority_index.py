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

    def scan(self, index=None, original=None):
        def link(caption,url):
            return f'<div id="content-core"><a href="{url}">{caption}</a></div>'.encode()
        pages = {self.root:link('2026', self.year), self.year:link('Portarias', self.index),
                 self.index:(index or self.index_html).encode(), ARTICLE:original or article()}
        def network(url,**options):
            return Response(url,pages[url],200,{'content-type':'text/html'})
        return scan_index(self.root,(date(2026,11,8),date(2026,11,9)),network,{'index_caption':'Portarias'})

    def test_old_original_found_from_current_index_and_appointment_ignored(self):
        result = self.scan()
        self.assertEqual(result['gaps'],[])
        row, = result['gazette_rechecks']
        self.assertEqual((row['date'],row['edition'],row['section'],row['url']),('2026-07-03','123-F','1 - Extra F',ARTICLE))
        self.assertEqual(len(row['document_digest']),64)

    def test_listing_alone_cannot_prove_an_authorization(self):
        result = self.scan(original=article('Autoriza a nomeação de candidatos aprovados.'))
        self.assertEqual(result['gazette_rechecks'],[])
        self.assertTrue(result['gaps'])
        wrong_host = self.scan(index=self.index_html.replace(ARTICLE,'https://other.example/not-an-act'))
        self.assertEqual(wrong_host['gazette_rechecks'],[])
        self.assertEqual(wrong_host['gaps'][0]['reason'],'authorization_index_original_source_unqualified')


class AllocationTests(TestCase):
    def test_balanced_table_is_role_specific_and_handles_colspans(self):
        table = ('<p>ANEXO</p><table><tr><td>Cargo</td><td>Escolaridade</td><td>Total de Vagas</td></tr>'
                 '<tr><td>Programador</td><td>NS</td><td>10</td></tr><tr><td>Auditor</td><td>NS</td><td>12</td></tr>'
                 '<tr><td colspan="2">TOTAL</td><td>22</td></tr></table>').encode()
        raw = article().replace(b'</div>\n  <div class="informacao',table+b'</div>\n  <div class="informacao')
        self.assertEqual(authorized_roles(raw),[{'title':'Programador','vacancies':10},{'title':'Auditor','vacancies':12}])
        for invalid in (raw.replace(b'>22<',b'>11<'), raw.replace(b'colspan="2"',b'rowspan="2"'),article()+table):
            self.assertEqual(authorized_roles(invalid),[])
