"""Verify Acre's dated archive rows and bounded month form."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.listings.range_acre import _verify_cover, listed
from rebuild.listings.publisher_rules import ACRE_MONTH_FORM
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response


class AcreArchiveTests(TestCase):
    def test_printed_masthead_must_match_both_date_and_issue(self):
        cover = ('Estado do Acre\nDiário Oficial\nAssinatura: 23/11/2026\n'
                 'Terça-feira, 24 de Novembro de 2026     Ano LIX - nº 14.400')
        _verify_cover(cover, '2026-11-24', 14400)
        with self.assertRaisesRegex(ValueError, 'masthead'):
            _verify_cover(cover, '2026-11-23', 14400)
        with self.assertRaisesRegex(ValueError, 'masthead'):
            _verify_cover(cover, '2026-11-24', 14399)

    def test_listing_reads_dates_from_their_own_rows(self):
        issue = '/download.php?arquivo=ABCDEFGHIJKLM'
        html = (f'<a href="{issue}">Diario Oficial nº 14400 24 de Novembro de 2026</a>'
                '<table><tr><td>23/11/2026</td><td><a href="/download.php?arquivo=BCDEFGHIJKLMN">'
                'Diário Oficial N° 14399</a></td></tr><tr><td>22/11/2026</td><td>'
                '<a href="https://other.gov.br/download.php?arquivo=CDEFGHIJKLMNO">'
                'Diário Oficial nº 14398</a></td></tr></table>')
        found = listed(Response(ACRE_MONTH_FORM, html.encode(), 200, {}))
        self.assertEqual({(day, number) for day, number, _ in found},
                         {('2026-11-24', 14400), ('2026-11-23', 14399)})

    def test_only_exact_month_form_is_allowed_after_the_root(self):
        def network(url, *args):
            return Response(url, b'public', 200, {})

        with TemporaryDirectory() as work:
            fetch = OfficialFetch(ACRE_MONTH_FORM, {'hosts': ['diario.ac.gov.br']},
                                  Path(work), monotonic() + 10, network=network)
            def submit(body):
                return fetch(ACRE_MONTH_FORM, parent=ACRE_MONTH_FORM, method='POST', body=body,
                             headers={'Content-Type': 'application/x-www-form-urlencoded'})
            with self.assertRaises(ValueError):
                submit(b'mesano=11%2F2026')
            fetch(ACRE_MONTH_FORM)
            with self.assertRaisesRegex(ValueError, 'unverified_acre_month_form'):
                submit(b'mesano=11%2F2026&extra=1')
            submit(b'mesano=11%2F2026')
            self.assertIsNotNone(fetch.receipts[-1]['sha256'])
