"""Verify dated Tocantins issue rows and masthead matching."""
from unittest import TestCase

from rebuild.listings.range_http import Response
from rebuild.listings.range_tocantins import ROOT, listed, verify_cover


class TocantinsReaderTests(TestCase):
    def test_requires_date_and_number_in_the_linked_row(self):
        html = ('<table><tr><td>Nº 7187</td><td>23/11/2026</td>'
                '<td><a title="Edição 7187" href="https://doe.to.gov.br/diario/5831/download">Baixar</a></td></tr>'
                '<tr><td>Nº 7186</td><td>19/11/2026</td>'
                '<td><a title="Edição 7188" href="https://doe.to.gov.br/diario/5830/download">Baixar</a></td></tr></table>')
        result = list(listed(Response(ROOT + 'busca', html.encode(), 200, {})))
        self.assertEqual(result, [('2026-11-23', 7187, 'https://doe.to.gov.br/diario/5831/download')])

    def test_verifies_printed_date_and_issue_on_same_line(self):
        cover = 'PODER EXECUTIVO\nANO XXXVIII - ESTADO DO TOCANTINS, SEGUNDA-FEIRA,23 DE NOVEMBRO DE 2026 7.187'
        verify_cover(cover, '2026-11-23', 7187)
        with self.assertRaisesRegex(ValueError, 'masthead'):
            verify_cover(cover, '2026-11-23', 7188)
        with self.assertRaisesRegex(ValueError, 'masthead'):
            verify_cover(cover, '2026-11-24', 7187)
