"""Test the Roraima month form and printed edition identity."""

from unittest import TestCase
from urllib.parse import urlencode

from rebuild.listings.publisher_rules import RR_DIARY, roraima_form
from rebuild.transport.http import Response
from rebuild.listings.range_roraima import _cover, _forms


MONTH = RR_DIARY + '_visualizar-mes/?ano=2026&mes=11'
FIELDS = {'doe': '2026/11/doe-20261123.pdf', 'ipconexao': '10.0.0.1',
          'dia': '24', 'mes': '11', 'ano': '2026', 'hora': '13:25:52'}


class RoraimaReaderTests(TestCase):
    def test_form_is_bound_to_month_edition_and_public_fields(self):
        self.assertTrue(roraima_form(MONTH, urlencode(FIELDS).encode()))
        self.assertFalse(roraima_form(MONTH, urlencode(dict(FIELDS, doe='2026/12/doe-20261223.pdf')).encode()))
        self.assertFalse(roraima_form(MONTH, urlencode(dict(FIELDS, extra='1')).encode()))

    def test_visible_listing_date_must_match_requested_pdf(self):
        fields = ''.join(f'<input type="hidden" name="{key}" value="{value}">' for key, value in FIELDS.items())
        row = ('<table><tr><td>23 / 11 / 2026</td><td>'
               f'<form method="post" action="../_visualizar-doe/">{fields}</form></td></tr></table>')
        self.assertEqual(list(_forms(Response(MONTH, row.encode(), 200, {}))),
                         [('2026-11-23', urlencode(FIELDS).encode())])
        wrong = row.replace('23 / 11', '22 / 11')
        self.assertEqual(list(_forms(Response(MONTH, wrong.encode(), 200, {}))), [])

    def test_requires_exact_date_printed_by_roraima(self):
        cover = 'Diário Oficial\ndo Estado de Roraima\nEdição N°: 5291\n23 de novembro de 2026'
        self.assertEqual(_cover(cover, '2026-11-23'), 5291)
        with self.assertRaisesRegex(ValueError, 'masthead'):
            _cover(cover, '2026-11-24')
