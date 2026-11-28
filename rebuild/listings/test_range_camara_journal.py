"""Regress Câmara's annual calendar, exact links and viewer identity."""
from calendar import Calendar, SUNDAY
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase

from rebuild.listings.range_camara_journal import ENTRY, LEGACY_PDF_HOST, MONTHS, ORIGIN, scan_camara_journal
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response


ROOT = 'https://www.camara.leg.br/'
INDEX = ORIGIN + '/diarios.asp?selCodColecaoCsv=D'
ANNUAL = ENTRY + '?selCodColecaoCsv=DCD&ano=2026&blnOnChange=0&enviar2=Pesquisar'
LISTED = ORIGIN + '/dc_20b.asp?selCodColecaoCsv=D&Datain=17/11/2026'
FILENAME = 'DCD0020261117001980000.PDF'
VIEWER = ORIGIN + f'/montaPdf.asp?narquivo={FILENAME}&npagina='
PDF_LINK = f'https://{LEGACY_PDF_HOST}/Imagem/d/pdf/{FILENAME}'
WINDOW = date(2026, 11, 16), date(2026, 11, 17)


def annual():
    months = []
    for month, label in enumerate(MONTHS, 1):
        days = list(Calendar(SUNDAY).itermonthdays(2026, month))
        cells = ''.join(f'<td class="calWeekDay">{day or ""}</td>' for day in days)
        if month == 11:
            cells = cells.replace('<td class="calWeekDay">17</td>', f'<td class="calWeekDaySel">'
                                  f'<a class="WeekDay" href="{LISTED.removeprefix(ORIGIN)}">17</a></td>')
        months.append(f'<tr><td><table><tr><td class="calMonthHead"><strong>{label}</strong></td></tr>'
                      f'<tr>{cells}</tr></table></td></tr>')
    return ('<form name="frmCima" action="/pesquisa_diario_basica.asp" method="post">'
            '<select id="selCodColecaoCsv" name="selCodColecaoCsv">'
            '<option selected value="DCD">Diários da Câmara dos Deputados</option></select>'
            '<select id="ano" name="ano"><option selected value="2026">2026</option></select></form>'
            '<table class="table-bordered"><tr><td><strong>2026</strong></td></tr>' + ''.join(months) + '</table>')


class CamaraJournalTest(TestCase):
    def scan(self, overrides=None, *, target=VIEWER):
        pages = {ROOT: f'<a href="{INDEX}">Diário</a>', INDEX: f'<a href="{ENTRY}">Calendário</a>',
                 ENTRY: annual(), ANNUAL: annual(), LISTED: (302, target),
                 target: f'<head><meta http-equiv="refresh" content="1; URL={PDF_LINK}#page="></head>'}
        pages.update(overrides or {})

        def network(url, method, body, headers, limit, deadline):
            value = pages[url]
            if isinstance(value, tuple):
                return Response(url, b'', value[0], {'location': value[1]})
            return Response(url, value.encode(), 200, {'content-type': 'text/html; charset=utf-8'})

        profile = {'navigation': [INDEX, ENTRY], 'archive_scope': 'Calendar primary editions',
                   'hosts': ['www.camara.leg.br', 'imagem.camara.leg.br', LEGACY_PDF_HOST]}
        with TemporaryDirectory() as folder:
            fetch = OfficialFetch(ROOT, profile, Path(folder), time.monotonic() + 10, network=network)
            result = scan_camara_journal(ROOT, WINDOW, fetch, profile)
        return result, {row['url']: row for row in fetch.receipts}

    def test_current_calendar_listing_is_distinct_from_body(self):
        result, receipts = self.scan()
        self.assertEqual(result['gaps'], [])
        self.assertEqual([(row['date'], row['edition_count']) for row in result['archive_coverage']],
                         [('2026-11-16', 0), ('2026-11-17', 1)])
        edition, = result['editions']
        self.assertEqual((edition['title'], edition['pdf_url'], edition['pdf_advertised_url'], edition['pdf_parent']),
                         ('Diário da Câmara dos Deputados nº 198', ORIGIN + '/Imagem/d/pdf/' + FILENAME, PDF_LINK, VIEWER))
        self.assertEqual(result['archive_coverage'][0]['sha256'], receipts[ANNUAL]['sha256'])
        self.assertEqual(receipts[LISTED]['parent'], ANNUAL)

    def test_wrong_year_cannot_support_an_empty_day(self):
        result, _ = self.scan({ANNUAL: annual().replace('<strong>2026</strong>', '<strong>2025</strong>')})
        self.assertEqual(result['archive_coverage'], [])
        self.assertEqual({gap['reason'] for gap in result['gaps']}, {'camara_journal_calendar_year_or_collection_mismatch'})
        self.assertEqual(len(result['gaps']), 2)

    def test_hidden_link_and_other_day_link_cannot_qualify_calendar_cell(self):
        for html, reason in (
            (annual().replace('>16</td>', '>16<a href="dc_20b.asp"></a></td>'),
             'camara_journal_calendar_day_unqualified'),
            (annual().replace('Datain=17/11/2026', 'Datain=18/11/2026'),
             'camara_journal_calendar_date_link_mismatch'),
        ):
            with self.subTest(reason=reason):
                result, _ = self.scan({ANNUAL: html})
                gap, = result['gaps']
                self.assertEqual(gap['reason'], reason)

    def test_wrong_viewer_date_and_separate_pdf_link_stay_unresolved(self):
        result, _ = self.scan(target=VIEWER.replace('20261117', '20261118'))
        self.assertEqual(result['editions'], [])
        self.assertEqual([row['reason'] for row in result['gaps']], ['camara_journal_viewer_identity_mismatch'])
        result, _ = self.scan({VIEWER: f'<meta http-equiv="refresh" content="1; URL={PDF_LINK.replace("198", "199")}">'})
        self.assertEqual(result['editions'], [])
        self.assertEqual([row['reason'] for row in result['gaps']], ['camara_journal_pdf_link_unqualified'])
