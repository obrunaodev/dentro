"""Exercise official member links, exact archive dates and native edition identity."""
from datetime import date
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest

from rebuild.core.encoding import digest
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.range_member_archive import scan_member
from rebuild.listings.range_member_gazettes import (
    DPMG_API, DPMG_APP, DPMG_HOME, DPMG_LANDING, DPMG_ORIGIN, DPMG_SCRIPT,
    TCESP_CALENDAR, TCESP_DAY_ROUTE, TCESP_HOME, TCESP_LANDING,
)
from rebuild.listings.test_daily_dou_continuation import pdf


DAY = date(2024, 11, 4)
PREVIOUS = date(2024, 11, 3)
DPMG_QUERY = DPMG_ORIGIN + DPMG_API + '?dataInicial=03%2F11%2F2024&dataFinal=04%2F11%2F2024'
TCESP_FIRST, TCESP_SECOND = (TCESP_DAY_ROUTE + f'2024/11/{day}' for day in (3, 4))
DPMG_PDFS = tuple(DPMG_ORIGIN + f'/file-dodp/service/download/DODP/10000000-2000-3000-4000-50000000000{i}/publico'
                  for i in (1, 2))
TCESP_PDFS = ['/pdf/2024/11/doe-tce-2024-11-04.pdf', '/pdf/2024/11/doe-tce-2024-11-04-extra.pdf']


def _json(value):
    return json.dumps(value).encode(), 'application/json'


def _pdf_dpmg(number, day='4 de novembro de 2024'):
    return pdf(1, [f'CIRCULAÇÃO IRRESTRITA – ANO III – BELO HORIZONTE, {day}, Nº {number}',
                   'O Diário Oficial Eletrônico da Defensoria Pública do Estado de Minas Gerais',
                   'Edital de concurso']), 'application/pdf'


def _pdf_tcesp(label):
    return pdf(1, [f'Diário Oficial Eletrônico do Tribunal de Contas do Estado de São Paulo • {label} •',
                   'https://www.tce.sp.gov.br/diariooficial',
                   'Data de disponibilização: 4 de novembro de 2024 • Data de publicação: 5 de novembro de 2024',
                   'SUMÁRIO', 'Comunicado de concurso']), 'application/pdf'


class MemberGazetteTests(unittest.TestCase):
    def setUp(self):
        self.attempts = []
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.bodies = Path(temp.name)
        self.dpmg_raw = f'<script>let text = "a'.encode() + b'\xa0' + f'b";</script><a href="{DPMG_LANDING}">Diário Oficial</a>'.encode()
        self.dpmg = {
            DPMG_HOME: self.dpmg_raw,
            DPMG_LANDING: f'<iframe id="iframeheight" src="{DPMG_APP}"></iframe>'.encode(),
            DPMG_APP: b'<link rel="preload" as="script" href="/publico/diarioeletronico/js/app.js">',
            DPMG_SCRIPT: f'let route = "{DPMG_API}"; const fields = {{dataInicial: inicio, dataFinal: fim}};'.encode(),
            DPMG_QUERY: _json([{'dataHoraPublicacao': str(DAY), 'publicado': True, 'urlDownload': url.removeprefix(DPMG_ORIGIN)}
                               for url in DPMG_PDFS]),
        }
        self.tcesp = {
            TCESP_HOME: f'<a href="{TCESP_LANDING}">Diário Oficial</a>'.encode(),
            TCESP_LANDING: TCESP_CALENDAR,
            TCESP_CALENDAR: f'<div id="sandbox-container"></div><script>let url = "{TCESP_DAY_ROUTE}";</script>'.encode(),
            TCESP_FIRST: _json({'file': None}),
            TCESP_SECOND: _json({'file': TCESP_PDFS}),
        }

    def _observe(self, home, responses):
        rule = {'official_suffixes': ['def.br', 'gov.br']}
        profile = {'hosts': [home.split('/')[2]], 'member_discovery': rule, 'member_source': {'member_url': home}}

        def network(url, *_):
            self.attempts.append(url)
            body = responses[url]
            if isinstance(body, str):
                return Response(url, b'', 301, {'location': body})
            if isinstance(body, tuple):
                body, content_type = body
            else:
                content_type = 'text/html; charset=utf-8'
            return Response(url, body, 200, {'content-type': content_type})

        fetch = OfficialFetch(home, profile, self.bodies, time.monotonic() + 30, network=network)
        return scan_member(home, (PREVIOUS, DAY), fetch, profile)

    @unittest.skipUnless(shutil.which('pdftotext'), 'native PDF tool required')
    def test_dpmg_keeps_two_same_day_editions_and_original_homepage_bytes(self):
        self.dpmg.update({url: _pdf_dpmg(index) for index, url in enumerate(DPMG_PDFS, 1)})
        result = self._observe(DPMG_HOME, self.dpmg)
        archive, calendar = result['archive_coverage']
        self.assertEqual(archive['pages'][0]['sha256'], digest(self.dpmg_raw))
        self.assertEqual(calendar['date_basis'], 'publication_date')
        self.assertEqual(calendar['status'], 'checked')
        self.assertEqual([day['edition_urls'] for day in calendar['days']], [[], list(DPMG_PDFS)])
        self.assertEqual([edition['title'] for edition in result['editions']],
                         ['Diário Oficial Eletrônico da DPMG · nº 1', 'Diário Oficial Eletrônico da DPMG · nº 2'])
        self.assertEqual([gap['reason'] for gap in result['gaps']], ['member_other_publication_channels_unverified'])

    @unittest.skipUnless(shutil.which('pdftotext'), 'native PDF tool required')
    def test_dpmg_pdf_for_a_different_day_keeps_the_archive_partial(self):
        self.dpmg.update({DPMG_PDFS[0]: _pdf_dpmg(1), DPMG_PDFS[1]: _pdf_dpmg(2, '5 de novembro de 2024')})
        result = self._observe(DPMG_HOME, self.dpmg)
        self.assertEqual(result['archive_coverage'][1]['status'], 'partial')
        self.assertEqual([edition['pdf_url'] for edition in result['editions']], [DPMG_PDFS[0]])
        self.assertEqual(result['gaps'][0]['reason'], 'dpmg_publication_pdf_identity_unverified')

    def test_dpmg_rejects_invalid_bytes_outside_ignored_scripts(self):
        self.dpmg[DPMG_HOME] += b'<p>Invalid \xa0text</p>'
        result = self._observe(DPMG_HOME, self.dpmg)
        self.assertEqual(self.attempts, [DPMG_HOME])
        self.assertEqual(result['archive_coverage'][0]['pages'], [])
        self.assertIn('invalid start byte', result['gaps'][0]['reason'])

    @unittest.skipUnless(shutil.which('pdftotext'), 'native PDF tool required')
    def test_tcesp_records_empty_day_and_keeps_disclosure_and_legal_dates(self):
        self.tcesp.update({TCESP_CALENDAR[:-1] + path: _pdf_tcesp(label)
                           for path, label in zip(TCESP_PDFS, ('12ª edição', '13ª edição extraordinária'), strict=True)})
        result = self._observe(TCESP_HOME, self.tcesp)
        calendar = result['archive_coverage'][1]
        self.assertEqual(calendar['status'], 'checked')
        self.assertEqual(calendar['days'][0]['edition_urls'], [])
        self.assertEqual(len(calendar['days'][1]['edition_urls']), 2)
        self.assertEqual([(x['date'], x['published_on'], x['date_basis']) for x in result['editions']],
                         [('2024-11-04', '2024-11-05', 'disclosure_date')] * 2)
        self.assertEqual(self.attempts.count(TCESP_LANDING), 1)
        self.assertEqual([gap['reason'] for gap in result['gaps']], [
            'tcesp_legal_publication_window_unverified', 'member_other_publication_channels_unverified'])

    def test_tcesp_rejects_wrong_date_and_foreign_pdf_edges(self):
        for bad in ('/pdf/2024/11/doe-tce-2024-11-03.pdf', 'https://foreign.gov.br/pdf/2024/11/2024-11-04.pdf'):
            with self.subTest(path=bad):
                self.attempts.clear()
                self.tcesp[TCESP_SECOND] = _json({'file': [bad]})
                result = self._observe(TCESP_HOME, self.tcesp)
                self.assertEqual(result['archive_coverage'][1]['status'], 'partial')
                self.assertEqual(self.attempts, [TCESP_HOME, TCESP_LANDING, TCESP_CALENDAR, TCESP_FIRST, TCESP_SECOND])
                self.assertEqual(result['gaps'][0]['reason'], 'tcesp_calendar_file_unverified')
