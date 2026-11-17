"""Verify the bounded public TJMG calendar and its signed-PDF gap."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from urllib.parse import parse_qs, urlsplit

from rebuild.listings.range_http import OfficialFetch, Response
from rebuild.listings.range_tjmg import scan_tjmg


ROOT = 'https://www.tjmg.jus.br/'
LANDING = ROOT + 'portal-tjmg/'
JOURNAL = LANDING + 'diarios-de-justica-eletronicos-djen/'
DAY = 'https://dje.tjmg.jus.br/diarioJudiciarioData.do'
MONTH = 'https://dje.tjmg.jus.br/diarioJudiciarioMesAno.do'
PROFILE = {'hosts': ['www.tjmg.jus.br', 'dje.tjmg.jus.br'], 'landing_url': LANDING,
           'journal_url': JOURNAL, 'date_url': DAY, 'month_url': MONTH}
WINDOW = (date(2026, 11, 2), date(2026, 11, 8))
CONTENT_TYPE = {'content-type': 'text/html;charset=ISO-8859-1'}


class TJMGArchiveTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.fetch = OfficialFetch(ROOT, PROFILE, Path(folder), time.monotonic() + 10, network=self._network)
        self.edital_date = '06/11/2026'
        self.edital_selection = 'tjmg|edital'

    def _network(self, url, method, body, headers, limit, deadline):
        self.assertEqual(method, 'GET')
        if url == ROOT:
            return Response(url, b'', 302, {'location': LANDING})
        if url == LANDING:
            html = f'<a href="{JOURNAL}">Diários</a>'
        elif url == JOURNAL:
            html = f'<a href="{DAY}">Todas as Edições</a>'
        elif url == DAY:
            html = """<script>function exibirDiarios() { window.open('diarioJudiciarioMesAno.do','janela') }</script>
                <a href="javascript:exibirDiarios()">Diários disponíveis</a>
                <form method="post"><input name="captcha_text" /></form>"""
        elif url == MONTH:
            html = """<form id="DiarioMesAnoForm" method="get" action="/diarioJudiciarioMesAno.do;jsessionid=abc">
                <input name="lista" type="submit" value="Pesquisar Diários" /></form>"""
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

    def test_outside_month_row_cannot_claim_coverage(self):
        self.edital_date = '30/10/2026'
        result = scan_tjmg(ROOT, WINDOW, self.fetch, profile=PROFILE)
        self.assertEqual([row['caderno'] for row in result['archive_coverage']], ['administrativo'])
        self.assertEqual(result['gaps'][0]['reason'], 'tjmg_calendar_edition_date_unverified')
