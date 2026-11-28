"""Test the official administrative inventory and the bounded public month form."""
from datetime import date
from pathlib import Path
import tempfile
import time
import unittest

from rebuild.listings.range_http import OfficialFetch
from rebuild.listings.publisher_rules import TRF4_MONTH_FORM
from rebuild.transport.http import Response, SourceFailure
from rebuild.listings.range_trf4_journal import HOME, JOURNAL, _month_rows


class Trf4JournalTests(unittest.TestCase):
    def test_only_the_requested_administrative_book_and_its_extra_issues_are_read(self):
        html = ('<div id="divConteudo"><strong class="titulo">Diário Eletrônico - Edições Anteriores</strong>'
                '<form name="form"><b>Agosto 2025</b><b>Publicações Judiciais</b>'
                '<a href="download.php?id_publicacao=62"><b>14/08/2025</b> - Diário Eletrônico Nº 40</a>'
                '<b>Publicações Administrativas</b>'
                '<a href="download.php?id_publicacao=61"><b>14/08/2025</b> - Diário Eletrônico Nº 41</a>'
                '<a href="download.php?id_publicacao=59"><b>14/08/2025</b> - Diário Eletrônico Extraordinário Nº 40</a>'
                '<div align="right"><a href="other">navigation</a></div></form></div>')

        def response(body):
            return Response(TRF4_MONTH_FORM, body.encode('iso-8859-1'), 200, {'content-type': 'text/html; charset=iso-8859-1'})

        records = _month_rows(response(html), (2025, 8))
        day = date(2025, 8, 14)
        self.assertEqual(records, {JOURNAL + 'download.php?id_publicacao=61': (day, '41', False),
                                   JOURNAL + 'download.php?id_publicacao=59': (day, '40', True)})
        with self.assertRaisesRegex(SourceFailure, 'trf4_journal_month_identity_unverified'):
            _month_rows(response(html), (2025, 7))
        with self.assertRaisesRegex(SourceFailure, 'trf4_journal_edition_identity_unverified'):
            _month_rows(response(html.replace('id_publicacao=59', 'id_publicacao=61')), (2025, 8))

    def test_exact_read_only_form_rejects_foreign_parent_and_non_month_fields(self):
        script = JOURNAL + 'js/js_consulta_diario.js?v-test'
        headers = {'content-type': 'application/x-www-form-urlencoded'}
        calls = []

        def network(url, method, body, headers, limit, deadline):
            calls.append((url, method, body))
            return Response(url, url.encode(), 200, {})

        with tempfile.TemporaryDirectory() as folder:
            fetch = OfficialFetch(HOME, {'hosts': ['www.trf4.jus.br']}, Path(folder), time.monotonic() + 3,
                                  network=network)
            fetch(HOME)
            fetch(script, parent=HOME)
            for parent, body in [(HOME, b'edAnteriores=2025_8'), (script, b'edAnteriores=2025_13'),
                                 (script, b'edAnteriores=2025_8&token=123')]:
                with self.subTest(parent=parent, body=body), self.assertRaisesRegex(SourceFailure, 'unverified_trf4_month_form'):
                    fetch(TRF4_MONTH_FORM, parent=parent, method='POST', body=body, headers=headers)
            fetch(TRF4_MONTH_FORM, parent=script, method='POST', body=b'edAnteriores=2025_8', headers=headers)
            receipt = fetch.receipts[-1]
            self.assertEqual((receipt['parent'], receipt['method']), (script, 'POST'))
            self.assertEqual((Path(folder) / receipt['sha256']).read_bytes(), TRF4_MONTH_FORM.encode())
        self.assertEqual(len(calls), 3)
