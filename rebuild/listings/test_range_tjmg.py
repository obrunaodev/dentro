"""Verify the bounded TJMG calendars, administrative copies and signed-PDF gap."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from urllib.parse import parse_qs, urlsplit

from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response, SourceFailure
from rebuild.listings.range_tjmg import scan_tjmg


ROOT = 'https://www.tjmg.jus.br/'
LANDING = ROOT + 'portal-tjmg/'
JOURNAL = LANDING + 'diarios-de-justica-eletronicos-djen/'
DAY = 'https://dje.tjmg.jus.br/diarioJudiciarioData.do'
MONTH = 'https://dje.tjmg.jus.br/diarioJudiciarioMesAno.do'
CONSULTATION = 'https://www8.tjmg.jus.br/juridico/diario/index.jsp'
ADMIN_COPY = CONSULTATION + '?dia=0511&completa=2inst%7Cadm'
PROFILE = {'hosts': ['www.tjmg.jus.br', 'dje.tjmg.jus.br', 'www8.tjmg.jus.br'], 'landing_url': LANDING,
           'journal_url': JOURNAL, 'date_url': DAY, 'month_url': MONTH}
WINDOW = (date(2026, 11, 2), date(2026, 11, 8))
CONTENT_TYPE = {'content-type': 'text/html;charset=ISO-8859-1'}


class TJMGArchiveTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.fetch = OfficialFetch(ROOT, PROFILE, Path(folder), time.monotonic() + 10, network=self._network)
        self.edital_date = '06/11/2026'
        self.edital_selection = 'tjmg|edital'
        self.consultation_year = '2026'
        self.consultation_body_date = '05/11/2026'
        self.consultation_link = CONSULTATION.replace('https:', 'http:')
        self.root_timeouts = 0

    def _network(self, url, method, body, headers, limit, deadline, *, idle_timeout=8):
        self.assertEqual(method, 'GET')
        if url == ROOT:
            if self.root_timeouts:
                self.root_timeouts -= 1
                raise SourceFailure('transport_TimeoutError')
            return Response(url, b'', 302, {'location': LANDING})
        if url == LANDING:
            html = f'<a href="{JOURNAL}">Diários</a>'
        elif url == JOURNAL:
            html = f'<a href="{DAY}">Todas as Edições</a><a href="{self.consultation_link}">Versão em HTML</a>'
        elif url == DAY:
            html = """<script>function exibirDiarios() { window.open('diarioJudiciarioMesAno.do','janela') }</script>
                <a href="javascript:exibirDiarios()">Diários disponíveis</a>
                <form method="post"><input name="captcha_text" /></form>"""
        elif url == MONTH:
            html = """<form id="DiarioMesAnoForm" method="get" action="/diarioJudiciarioMesAno.do;jsessionid=abc">
                <input name="lista" type="submit" value="Pesquisar Diários" /></form>"""
        elif url in (CONSULTATION, ADMIN_COPY):
            html = self._consultation(url == ADMIN_COPY)
        else:
            query = parse_qs(urlsplit(url).query, encoding='iso-8859-1')
            self.assertEqual(query['lista'], ['Pesquisar Diários'])
            self.assertIn('%E1', url)
            scope, = query['tipoDiario']
            day = '05/11/2026' if scope == '2inst|adm' else self.edital_date
            selected = scope if scope == '2inst|adm' else self.edital_selection
            html = f"""<input name="ano" value="2026"><option value="11" selected>Novembro</option>
                <option value="{selected}" selected>Escopo</option><div>Resultado da busca</div>
                <a href="javascript:retornaValores('{day}')">Edição</a>
                <a href="javascript:retornaValores('09/11/2026')">Outra edição</a>"""
        return Response(url, html.encode('iso-8859-1'), 200, CONTENT_TYPE)

    def _consultation(self, selected):
        attribute = ' selected="selected"' if selected else ''
        body = f"""<div align="justify" class="corpo"><p><b>PRESIDÊNCIA</b></p><p>Chefe de Gabinete</p>
                    <p>{self.consultation_body_date}</p><p>Ato do expediente administrativo.</p></div>""" if selected else ''
        return f"""<html><body><form method="get" name="pesquisa" action="index.jsp">
            <select name="dia"><option value="0511"{attribute}>05/11/{self.consultation_year} - Quinta</option></select>
            <select name="completa" id="selCompleta"><option value="2inst|adm"{attribute}>Administrativo</option>
                <option value="2inst|2inst">2ª Instância</option></select>
            </form>{body}</body></html>"""

    def test_preserves_calendar_coverage_with_challenge_gap(self):
        result = scan_tjmg(ROOT, WINDOW, self.fetch, profile=PROFILE)
        self.assertEqual(result['editions'], [])
        self.assertEqual(result['publications'], [])
        coverage = {entry['caderno']: entry['edition_dates'] for entry in result['archive_coverage']}
        self.assertEqual(coverage, {'administrativo': ['2026-11-05'], 'editais': ['2026-11-06']})
        self.assertEqual(result['gaps'], [{'reason': 'tjmg_signed_pdf_captcha', 'url': DAY, 'kind': 'edition_body'}])
        self.assertEqual([item['parent'] for item in self.fetch.receipts],
                         [None, ROOT, LANDING, JOURNAL, DAY, MONTH, MONTH])

    def test_wrong_calendar_cannot_claim_coverage(self):
        self.edital_selection = '2inst|adm'
        result = scan_tjmg(ROOT, WINDOW, self.fetch, profile=PROFILE)
        self.assertEqual([row['caderno'] for row in result['archive_coverage']], ['administrativo'])
        self.assertEqual(result['gaps'][0]['reason'], 'tjmg_calendar_selected_scope_unverified')

    def test_shared_portal_landing_retries_only_a_transient_timeout(self):
        self.root_timeouts = 1
        result = scan_tjmg(ROOT, WINDOW, self.fetch, profile=PROFILE)
        self.assertEqual(len(result['archive_coverage']), 2)
        self.assertEqual([(row['url'], row['status']) for row in self.fetch.receipts[:3]],
                         [(ROOT, None), (ROOT, 302), (LANDING, 200)])

    def test_outside_month_row_cannot_claim_coverage(self):
        self.edital_date = '30/10/2026'
        result = scan_tjmg(ROOT, WINDOW, self.fetch, profile=PROFILE)
        self.assertEqual([row['caderno'] for row in result['archive_coverage']], ['administrativo'])
        self.assertEqual(result['gaps'][0]['reason'], 'tjmg_calendar_edition_date_unverified')

    def test_retains_only_official_administrative_consultation_copy(self):
        result = scan_tjmg(ROOT, WINDOW, self.fetch, profile={**PROFILE, 'html_archive_url': CONSULTATION})
        coverage = result['archive_coverage'][-1]
        copy, = coverage['pages']
        receipt = self.fetch.receipts[-1]
        self.assertEqual(coverage['kind'], 'official_gazette_html_consultation')
        self.assertEqual(coverage['edition_dates'], ['2026-11-05'])
        self.assertEqual(coverage['status'], 'available')
        self.assertEqual(copy, {'date': '2026-11-05', 'url': ADMIN_COPY, 'sha256': receipt['sha256']})
        self.assertEqual((self.fetch.receipts[-2]['parent'], receipt['parent']), (JOURNAL, CONSULTATION))
        self.assertEqual(result['editions'], [])
        self.assertEqual(result['publications'], [])
        self.assertEqual(result['gaps'], [{'reason': 'tjmg_signed_pdf_captcha', 'url': DAY, 'kind': 'edition_body'}])

    def test_yearless_query_cannot_reuse_a_date_from_another_year(self):
        self.consultation_year = '2025'
        result = scan_tjmg(ROOT, WINDOW, self.fetch, profile={**PROFILE, 'html_archive_url': CONSULTATION})
        self.assertEqual(result['archive_coverage'][-1]['pages'], [])
        self.assertEqual(result['gaps'][-1]['reason'], 'tjmg_consultation_edition_date_unavailable')
        self.assertEqual(self.fetch.receipts[-1]['url'], CONSULTATION)

    def test_selected_date_does_not_override_a_conflicting_body_date(self):
        self.consultation_body_date = '06/11/2026'
        result = scan_tjmg(ROOT, WINDOW, self.fetch, profile={**PROFILE, 'html_archive_url': CONSULTATION})
        self.assertEqual(result['archive_coverage'][-1]['status'], 'partial')
        self.assertEqual(result['archive_coverage'][-1]['edition_dates'], [])
        self.assertEqual(result['gaps'][-1]['reason'], 'tjmg_consultation_body_date_unverified')

    def test_consultation_must_be_linked_from_the_publisher(self):
        self.consultation_link = '/unrelated.html'
        result = scan_tjmg(ROOT, WINDOW, self.fetch, profile={**PROFILE, 'html_archive_url': CONSULTATION})
        self.assertEqual(len(result['archive_coverage']), 2)
        self.assertEqual(result['gaps'][-1]['reason'], 'tjmg_reviewed_archive_link_missing')
        self.assertNotIn(CONSULTATION, [receipt['url'] for receipt in self.fetch.receipts])
