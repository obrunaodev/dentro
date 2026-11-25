"""Test municipal HTML actor, publication date and scoped list boundaries."""

from datetime import date
import json
from unittest import TestCase

from rebuild.listings.range_http import Response
from rebuild.listings.range_municipal_html import listed, original_text

ROOT='https://example.gov.br/diario-oficial'
ACT=ROOT+'/24-11-2026/10/edital'
DAY='2026-11-24'


class MunicipalHtmlTests(TestCase):
    def test_requires_matching_card_date_and_coalesces_duplicate_link(self):
        raw=(f'<div class="news-box"><ul class="news-meta"><li>24/11/2026</li></ul>'
             f'<a href="{ACT}">Edital</a><a href="{ACT}">Veja</a></div>').encode()
        self.assertEqual(listed(Response(ROOT,raw,200,{}),ROOT),{ACT:DAY})
        with self.assertRaisesRegex(ValueError,'disagree'):
            listed(Response(ROOT,raw.replace(b'>24/11/',b'>25/11/'),200,{}),ROOT)

    def test_original_requires_authority_in_metadata_and_act_body(self):
        metadata={'@type':'Article','mainEntityOfPage':{'@id':ACT},'datePublished':DAY,'headline':'Edital',
                  'publisher':{'url':'https://example.gov.br','name':'Prefeitura de Exemplo'},
                  'articleSection':'Diário Oficial'}
        raw=(f'<script type="application/ld+json">{json.dumps(metadata)}</script>'
             '<div class="news-details"><div class="new-txt"><ul class="news-meta"><li>24/11/2026</li></ul>'
             '<h1 class="titulo-publicacao">Edital</h1></div>'
             '<div class="new-txt">Município de Exemplo/MG publica o edital.</div></div>').encode()
        profile={'publisher_names':['prefeitura de exemplo'],'issuer_pattern':r'municipio de exemplo/mg'}
        self.assertIn('publica o edital',original_text(Response(ACT,raw,200,{}),ROOT,DAY,profile))
        with self.assertRaisesRegex(ValueError,'issuer'):
            original_text(Response(ACT,raw.replace(b'Exemplo/MG',b'Exemplo do Sul/MG'),200,{}),ROOT,DAY,profile)

    def test_continues_same_date_to_advertised_second_page(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from rebuild.listings.range_municipal_html import _dated_cards

        other=ACT.replace('/10/','/11/')
        older=ACT.replace('24-11','23-11').replace('/10/','/9/')
        def card(url, day):
            return (f'<div class="news-box"><ul class="news-meta"><li>{day}/11/2026</li></ul>'
                    f'<a href="{url}">Edital</a></div>')
        listing={ROOT:card(ACT,24)+'<ul class="pagination"><li><a href="?pagina=2">2</a></li></ul>',
                 ROOT+'?pagina=2':card(other,24)+card(older,23)}
        with TemporaryDirectory() as temp:
            def fetch(url, *, parent):
                return Response(url,listing[url].encode(),200,{})
            fetch.directory=Path(temp)
            receipt={'archive_coverage':[],'gaps':[]}
            self.assertEqual(list(_dated_cards(ROOT,DAY,fetch,receipt)),
                             [(ACT,ROOT),(other,ROOT+'?pagina=2')])
            self.assertEqual(receipt['gaps'],[])
