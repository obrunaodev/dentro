"""Regress publisher date, provenance, and completeness checks for BASF and TCU."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase
from urllib.parse import urlencode

from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response, SourceFailure
from rebuild.listings.range_senado import BASF, BASF_PATH, SENADO, SENADO_HOME, SENADO_PORTAL, scan_senado
from rebuild.listings.range_tcu import BTCU, FILTERS, TCU_LEGACY, TCU_PORTAL, scan_tcu


FIRST = date(2026, 11, 2)
SECOND = date(2026, 11, 3)
WINDOW = (FIRST, SECOND)
CAMARA = 'https://www.camara.leg.br/'
TCE = 'https://www.tce.mg.gov.br/Noticia/Detalhe/37'
SENADO_LANDING = SENADO_PORTAL + '/hpsenado'
FAQ = SENADO_PORTAL + '/perguntas-frequentes'
BASF_SCRIPT = SENADO + '/transparencia/js/funcoes_basf.js'
BTCU_SCRIPT = TCU_PORTAL + '_next/static/chunks/bulletin-new-build.js'
TCU_PDF = 'https://btcu.apps.tcu.gov.br/api/obterDocumentoPdf/123'
BASF_PDF = SENADO + '/transparencia/SECRH/BASF/2026/11nov/Bap20000_1.pdf'
BASF_PDF_B = SENADO + '/transparencia/SECRH/BASF/2026/11nov/Bap20001_2.pdf'
SENATE_PROFILE = {'archive_scope': 'BASF fixture', 'hosts': ['www.camara.leg.br', 'www.senado.leg.br', 'www12.senado.leg.br']}
TCU_PROFILE = {'archive_scope': 'TCU fixture', 'hosts': ['www.tce.mg.gov.br', 'www.tcu.gov.br', 'portal.tcu.gov.br',
                                                       'btcu.apps.tcu.gov.br']}


def _basf_url(day):
    return SENADO + BASF_PATH + '?' + urlencode({'datep': day.strftime('%d/%m/%Y')})


def _tcu_url(day):
    return BTCU + '?' + urlencode({name: day.isoformat() for name in FILTERS})


def _tcu_day(day, results):
    fields = ''.join(f'<input type="date" id="{name}" value="{day.isoformat()}">' for name in ('startDate', 'endDate'))
    return f'<article>{fields}{results}</article>'


def _tcu_inventory(day, count=1, pages=1, pdf=TCU_PDF):
    return (f'<input id="header" min="1" max="{pages}" value="1"><p>1 - 1 de {count}</p>'
            '<table data-slot="table"><thead><tr><th>Caderno</th><th>Edição Nº</th><th>Data de Publicação</th>'
            f'<th>Assunto</th></tr></thead><tbody><tr><td>Administrativo</td><td><a href="{pdf}">9/{day.year}</a></td>'
            f'<td>{day:%d/%m/%Y}</td><td>Matérias administrativas e de gestão</td></tr></tbody></table>')


def _basf_inventory(day, second_url=BASF_PDF_B):
    return ('<div id="variosBASFs">'
            f'<span onclick="selecionaBASF(\'{BASF_PDF}\');">nº: 20000 - Seção 1 de {day:%d/%m/%Y}</span>'
            f'<span onclick="selecionaBASF(\'{second_url}\');">nº: 20001 - Seção 2 de {day:%d/%m/%Y}</span>'
            '<iframe id="mostraBASF"></iframe></div>')


class PublicBulletinTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Path(temporary.name)
        self.timeouts = []
        self.pages = {
            CAMARA: '<a href="http://www.senado.leg.br">Senado</a>',
            SENADO_HOME: Response(SENADO_HOME, b'', 302, {'location': SENADO_LANDING}),
            SENADO_LANDING: f'<a href="{FAQ}">Perguntas Frequentes</a>',
            FAQ: f'<a href="{BASF}">Boletim Administrativo do Senado Federal</a>',
            BASF: '<input id="datepickerBASF" name="datep"><script src="../js/funcoes_basf.js"></script>',
            BASF_SCRIPT: f"$.ajax({{type: 'get', data: 'datep=' + dia, url: '{BASF_PATH}'}});",
            _basf_url(FIRST): '<div id="zeroBASF">N&atilde;o encontrado boletim para a data informada.</div>',
            _basf_url(SECOND): _basf_inventory(SECOND),
            TCE: '<table><tr><td><a href="http://www.tcu.gov.br/">Tribunal de Contas da União</a></td></tr></table>',
            TCU_LEGACY: "<script>document.location.href = 'http://portal.tcu.gov.br/'</script>",
            TCU_PORTAL: '<a href="/btcu">Boletim do Tribunal de Contas da União</a>',
            BTCU: '<script src="/_next/static/chunks/bulletin-new-build.js"></script>',
            BTCU_SCRIPT: 'e.set("dataPublicacaoInicial",D.startDate),e.set("dataPublicacaoFinal",D.endDate)',
            _tcu_url(FIRST): _tcu_day(FIRST, '<span>Nenhum resultado encontrado.</span>'),
            _tcu_url(SECOND): _tcu_day(SECOND, _tcu_inventory(SECOND)),
        }

    def _fetch(self, root, profile):
        def network(url, method, body, headers, limit, deadline, **options):
            self.timeouts.append((url, options.get('idle_timeout')))
            page = self.pages[url]
            if callable(page):
                page = page(options.get('idle_timeout'))
            if isinstance(page, Response):
                return page
            return Response(url, page.encode(), 200, {'content-type': 'text/html; charset=utf-8'})

        return OfficialFetch(root, profile, self.store, monotonic() + 5, network=network)

    def test_basf_public_date_query_lists_empty_and_separate_sections(self):
        fetch = self._fetch(CAMARA, SENATE_PROFILE)
        result = scan_senado(CAMARA, WINDOW, fetch, SENATE_PROFILE)
        self.assertEqual(result['gaps'], [])
        self.assertEqual([row['edition_count'] for row in result['archive_coverage']], [0, 2])
        self.assertEqual([edition['pdf_url'] for edition in result['editions']], [BASF_PDF, BASF_PDF_B])
        self.assertEqual([edition['pdf_parent'] for edition in result['editions']], [_basf_url(SECOND)] * 2)
        self.assertEqual(fetch.receipts[-1]['parent'], BASF_SCRIPT)
        self.pages[_basf_url(SECOND)] = f'<div id="umBASF"><iframe src="{BASF_PDF}"></iframe></div>'
        result = scan_senado(CAMARA, WINDOW, self._fetch(CAMARA, SENATE_PROFILE), SENATE_PROFILE)
        self.assertEqual(result['gaps'], [])
        self.assertEqual([row['edition_count'] for row in result['archive_coverage']], [0, 1])

    def test_basf_rejects_another_date_and_an_offsite_pdf(self):
        offsite = BASF_PDF_B.replace('www.senado.leg.br', 'other.example.org')
        ambiguous = _basf_inventory(SECOND).replace('<span onclick=', '<span onclick="unreviewed()" onclick=', 1)
        for malformed in (_basf_inventory(FIRST), _basf_inventory(SECOND, offsite), ambiguous):
            with self.subTest(malformed=malformed):
                self.pages[_basf_url(SECOND)] = malformed
                result = scan_senado(CAMARA, WINDOW, self._fetch(CAMARA, SENATE_PROFILE), SENATE_PROFILE)
                self.assertEqual(result['editions'], [])
                self.assertEqual([row['date'] for row in result['archive_coverage']], [FIRST.isoformat()])
                self.assertEqual(result['gaps'][0]['date'], SECOND.isoformat())

    def test_tcu_pdf_follows_the_roster_and_exact_filtered_page(self):
        fetch = self._fetch(TCE, TCU_PROFILE)
        result = scan_tcu(TCE, WINDOW, fetch, TCU_PROFILE)
        self.assertEqual([row['edition_count'] for row in result['archive_coverage']], [0, 1])
        self.assertFalse(result['gaps'])
        self.assertEqual(result['editions'][0]['pdf_url'], TCU_PDF)
        self.assertEqual(result['editions'][0]['pdf_parent'], _tcu_url(SECOND))
        self.assertEqual([receipt['parent'] for receipt in fetch.receipts[:4]], [None, TCE, TCU_LEGACY, TCU_PORTAL])
        self.pages[TCU_LEGACY] = "<script>document.location.href = 'http://unknown.example.org/'</script>"
        with self.assertRaisesRegex(SourceFailure, 'tcu_portal_redirect_unqualified'):
            scan_tcu(TCE, WINDOW, self._fetch(TCE, TCU_PROFILE), TCU_PROFILE)

    def test_tcu_requires_complete_inventory_and_matching_dates(self):
        for malformed in (_tcu_day(SECOND, _tcu_inventory(FIRST)),
                          _tcu_day(FIRST, _tcu_inventory(SECOND)),
                          _tcu_day(SECOND, _tcu_inventory(SECOND, count=2)),
                          _tcu_day(SECOND, _tcu_inventory(SECOND, pages=2))):
            with self.subTest(malformed=malformed):
                self.pages[_tcu_url(SECOND)] = malformed
                result = scan_tcu(TCE, WINDOW, self._fetch(TCE, TCU_PROFILE), TCU_PROFILE)
                self.assertEqual(result['editions'], [])
                self.assertEqual([row['date'] for row in result['archive_coverage']], [FIRST.isoformat()])
                self.assertEqual(result['gaps'][0]['date'], SECOND.isoformat())

    def test_tcu_extends_only_a_slow_verified_legacy_route(self):
        original = self.pages[TCU_LEGACY]

        def slow(timeout):
            if timeout is None:
                raise SourceFailure('transport_TimeoutError')
            return original

        self.pages[TCU_LEGACY] = slow
        result = scan_tcu(TCE, WINDOW, self._fetch(TCE, TCU_PROFILE), TCU_PROFILE)
        self.assertEqual(result['gaps'], [])
        self.assertEqual([call for call in self.timeouts if call[0] == TCU_LEGACY],
                         [(TCU_LEGACY, None), (TCU_LEGACY, 25)])
