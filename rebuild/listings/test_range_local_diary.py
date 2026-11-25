"""Check municipal diary row and controller edition identity."""

from datetime import date
from unittest import TestCase

from rebuild.listings.range_http import Response
from rebuild.listings.range_local_diary import _controller_editions, _references

DAY = date(2026, 11, 24)
ROOT = 'https://city.example.gov.br/diario/'


class LocalDiaryTests(TestCase):
    def test_read_same_row_date_and_ignore_duplicate_cosmetic_class(self):
        html = (b'<table><tr><td>123/2026</td><td>24/11/2026</td><td>'
                b'<a class="x" class="y" href="123.pdf">PDF</a></td></tr>'
                b'<tr><td>122/2026</td><td>23/11/2026</td><td><a href="122.pdf">PDF</a></td></tr></table>')
        profile = {'edition_link':r'https://city[.]example[.]gov[.]br/diario/[0-9]+[.]pdf',
                   'listing_number':r'([0-9]+)/2026'}
        self.assertEqual(_references(Response(ROOT,html,200,{}),DAY,profile), [('123',ROOT+'123.pdf')])

    def test_controller_rejects_pdf_link_bound_to_other_date(self):
        html = (b'<div class="card-jornal" onclick="acaoCard(\'123\', \'24/11/2026\', \'0\', \'entry\', '
                b"\'?acao=md_pmj_doem_jornal_externo_imprimir_pdf&id_orgao_publicacao=0&num_edicao=123&data_publicacao=20261123\')\"></div>")
        with self.assertRaisesRegex(ValueError, 'identity'):
            list(_controller_editions(Response(ROOT,html,200,{}),DAY))

    def test_pdfjs_link_requires_the_listed_edition_number(self):
        from rebuild.listings.range_local_diary import _viewer_pdf

        raw = b'<meta property="og:title" content="14"><script>defaultUrl: { value: \'/uploads/issue.pdf\' }</script>'
        response = Response(ROOT,raw,200,{})
        self.assertEqual(_viewer_pdf(response,'14'),'https://city.example.gov.br/uploads/issue.pdf')
        with self.assertRaisesRegex(ValueError,'edition'):
            _viewer_pdf(response,'15')

    def test_cover_rejects_neighbor_with_same_name_prefix(self):
        from rebuild.listings.range_local_diary import _verify_pdf_cover

        profile = {'publisher':'santa rita','printed_power':'poder executivo'}
        _verify_pdf_cover('Santa Rita/MG, 24 de novembro de 2026\nPoder Executivo',DAY,'1',profile)
        with self.assertRaisesRegex(ValueError,'issuer'):
            _verify_pdf_cover('Santa Rita do Sul/MG, 24 de novembro de 2026\nPoder Executivo',DAY,'1',profile)

    def test_prefecta_signature_binds_city_only_at_uf_suffix(self):
        from rebuild.listings.range_local_diary import _verify_pdf_cover

        profile = {'publisher':'exemplo','printed_power':'poder executivo'}
        _verify_pdf_cover('Poder Executivo\n24 de novembro de 2026\nNome Prefeita Municipal de Exemplo-MG',
                          DAY,'1',profile)
        with self.assertRaisesRegex(ValueError,'issuer'):
            _verify_pdf_cover('Poder Executivo\n24 de novembro de 2026\nPrefeitura de Exemplo do Norte-MG',
                              DAY,'1',profile)

    def test_article_card_uses_its_own_date_and_download(self):
        html = (b'<article class="edition"><strong>Edicao n. 15</strong>23/11/2026'
                b'<a href="15.pdf">Baixar</a></article>'
                b'<article class="edition">Edicao n. 16 24/11/2026<a href="16.pdf">Baixar</a></article>'
                b'<a href="99.pdf">Edicao n. 99 24/11/2026</a>')
        profile = {'edition_row_class':'edition',
                   'edition_link':r'https://city[.]example[.]gov[.]br/diario/[0-9]+[.]pdf',
                   'listing_number':r'edicao n[.] ([0-9]+)'}
        self.assertEqual(_references(Response(ROOT,html,200,{}),DAY,profile), [('16',ROOT+'16.pdf')])
