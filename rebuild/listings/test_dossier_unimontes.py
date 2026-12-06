"""Unimontes self-run events, from the department lists of concurso.unimontes.br saved on 2026-12-06.

Each fixture keeps the portal's own <ul> blocks verbatim: the home page's department links and the document
lists of four department pages.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase

from rebuild.core.encoding import digest
from rebuild.listings import dossier_unimontes as unimontes
from rebuild.listings.dossier_event_discovery import EventFetch, resolve
from rebuild.listings.dossier_event_identity import opening
from rebuild.listings.dossier_events import read_directories
from rebuild.listings.dossier_manifest import initial_routes, manifest
from rebuild.transport.http import Response


FIXTURES = Path(__file__).with_name('fixtures') / 'unimontes'
PORTAL = 'https://concurso.unimontes.br/'
UPLOADS = PORTAL + 'wp-content/uploads/'
ISSUER = 'Universidade Estadual de Montes Claros'
PAGES = {'computacao': 'departamento-de-ciencias-da-computacao', 'agrarias': 'departamento-de-ciencias-agrarias',
         'clinica-medica': 'departamento-de-clinica-cirurgica-2',
         'educacao-fisica': 'departamento-de-educacao-fisica-e-do-desporto'}
COMPUTACAO = UPLOADS + '2026/06/Edital-01_2026-do-Departamento-de-Ciencias-da-Computacao.pdf'
HEADING = ('GOVERNO DO ESTADO DE MINAS GERAIS EDITAL DE CONCURSO PÚBLICO DA UNIVERSIDADE ESTADUAL DE MONTES '
           'CLAROS - UNIMONTES Nº {}/2026 CONCURSO PÚBLICO DE PROV AS E TÍTULOS PARA PROVIMENTO DE CARGOS DA '
           'CARREIRA DE PROFESSOR DE EDUCAÇÃO SUPERIOR DA UNIVERSIDADE ESTADUAL DE MONTES CLAROS {} O Reitor da '
           'Universidade Estadual de Montes Claros – Unimontes, no uso de suas atribuições legais')


def page(url, name):
    return Response(url, (FIXTURES / f'{name}.html').read_bytes(), 200, {'content-type': 'text/html; charset=UTF-8'})


def portal():
    return {PORTAL: page(PORTAL, 'home'),
            **{f'{PORTAL}{path}/': page(f'{PORTAL}{path}/', name) for name, path in PAGES.items()}}


class Network:
    """Replay exact HTTP responses at the I/O boundary."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, url, method, body, headers, allowance, deadline):
        self.calls.append(url)
        return self.responses[url]


class UnimontesEventTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.entries = read_directories(Path(__file__).with_name('dossier_event_directories.json'))

    def _resolve(self, number, gazette, department, responses=None):
        expected = opening(ISSUER, f'{number}/2026', '2026-07-03', gazette)
        text = HEADING.format(f'{number:02d}', department)
        source = {'url': gazette, 'sha256': digest(text.encode()), 'text': text, 'hrefs': ()}
        network = Network(portal() if responses is None else responses)
        fetch = EventFetch(gazette, self.directory, time.monotonic() + 10, network=network)
        return resolve(expected, source, fetch, directories=self.entries), network.calls

    def test_department_page_listing_the_exact_opening_is_the_event(self):
        proof, calls = self._resolve(1, COMPUTACAO, 'DEPARTAMENTO DE CIÊNCIAS DA COMPUTAÇÃO')
        url = PORTAL + PAGES['computacao'] + '/'
        self.assertEqual(proof['state'], 'resolved')
        self.assertEqual({key: proof['event'][key] for key in ('organizer', 'reader', 'id', 'url', 'title')},
                         {'organizer': 'institution', 'reader': 'unimontes', 'id': '1/2026', 'url': url,
                          'title': 'Departamento de Ciências da Computação'})
        self.assertEqual(calls, [PORTAL, url])
        self.assertEqual([item['url'] for item in proof['event']['receipts']], [PORTAL, url])

    def test_the_longer_department_name_wins_and_the_page_gets_its_slash(self):
        # The home page links Educação Física without the trailing slash; the portal answers that with a 301.
        gazette = UPLOADS + '2026/07/Edital-26-Educacao-Fisica-e-do-Desporto.pdf'
        proof, calls = self._resolve(26, gazette, 'DEPARTAMENTO DE EDUCAÇÃO FÍSICA E DO DESPORTO')
        self.assertEqual(proof['event']['url'], PORTAL + PAGES['educacao-fisica'] + '/')
        self.assertEqual(calls[-1], PORTAL + PAGES['educacao-fisica'] + '/')

    def test_a_department_page_that_does_not_link_the_opening_is_pending(self):
        other = UPLOADS + '2026/06/Edital-01_2026-outro.pdf'
        proof, _ = self._resolve(1, other, 'DEPARTAMENTO DE CIÊNCIAS DA COMPUTAÇÃO')
        self.assertEqual((proof['state'], proof['issue']), ('pending', 'institution_opening_backlink_missing'))

    def test_an_opening_listed_under_another_edital_number_is_pending(self):
        proof, _ = self._resolve(2, COMPUTACAO, 'DEPARTAMENTO DE CIÊNCIAS DA COMPUTAÇÃO')
        self.assertEqual(proof['issue'], 'institution_opening_label_mismatch')

    def test_a_heading_without_one_known_department_requests_no_department_page(self):
        for heading in ('DEPARTAMENTO DE ASTRONOMIA', 'DEPARTAMENTO DE ARTES E DEPARTAMENTO DE HISTÓRIA'):
            proof, calls = self._resolve(1, COMPUTACAO, heading)
            self.assertEqual(proof['issue'], 'institution_department_unidentified')
            self.assertEqual(calls, [PORTAL])

    def test_department_names_split_by_pdf_extraction_still_match(self):
        home = page(PORTAL, 'home')
        text = HEADING.format('22', 'DEPARTAMENTO DE SAÚDE MENTAL E SAÚDE COLETIV A')
        url, title = unimontes._department(home, unimontes._StaticHandoffHTML(home.raw.decode()), text)
        self.assertEqual(url, PORTAL + 'constituicao-de-comissao-de-concurso-publico-do-departamento-de-saude-mental'
                                       '-e-coletiva/')
        self.assertEqual(title, 'Departamento de Saúde Mental e Saúde Coletiva')

    def test_ifmg_portal_still_holds_without_a_request(self):
        expected = opening('Instituto Federal de Educação, Ciência e Tecnologia de Minas Gerais', '374/2025',
                           '2025-05-14', 'https://www.in.gov.br/web/dou/-/edital-n-374/2025-629473839')
        source = {'url': expected.gazette, 'sha256': digest(b'x'), 'text': 'Sem banca', 'hrefs': ()}
        network = Network({})
        fetch = EventFetch(expected.gazette, self.directory, time.monotonic() + 10, network=network)
        proof = resolve(expected, source, fetch, directories=self.entries)
        self.assertEqual((proof['issue'], network.calls), ('institution_reader_pending', []))


class UnimontesInventoryTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.responses = {}

    def _manifest(self, name, number, gazette):
        expected = opening(ISSUER, f'{number}/2026', '2026-07-03', gazette)
        event = {'organizer': 'institution', 'reader': 'unimontes', 'id': f'{number}/2026',
                 'url': f'{PORTAL}{PAGES[name]}/', 'title': 'Departamento', 'receipts': []}
        proof = {'opening': expected._asdict(), 'event': event}
        routes = initial_routes(event)
        self.assertEqual(routes, [{'tab': 'parent_references', 'page': 1}, {'tab': 'documents', 'page': 1}])
        network = Network({**portal(), **self.responses})
        return manifest(proof, routes[1], self.directory, time.monotonic() + 10, network)

    def test_rows_stop_where_an_older_concurso_of_the_department_begins(self):
        result = self._manifest('agrarias', 7, UPLOADS + '2026/07/Edital-07-Agrarias.pdf')
        self.assertEqual(result['gaps'], [])
        self.assertEqual([(row['title'][:24], row['listed_on']) for row in result['entries']], [
            ('3ª Retificação – Edital ', '2026-11-06'), ('Resultado de Pedido de I', '2026-11-05'),
            ('2ª Retificação – Edital ', '2026-10-14'), ('1ª Retificação – Edital ', '2026-09-03'),
            ('Edital 07 – Departamento', '2026-07-03')])
        self.assertTrue(all(row['format'] == 'pdf' for row in result['entries']))
        self.assertEqual(result['parent']['url'], PORTAL + PAGES['agrarias'] + '/')

    def test_rows_stop_at_a_newer_edital_listed_above(self):
        newer = (f'<ul><li><a href="{UPLOADS}2027/03/Convocacao.pdf">Convocação – em 10/04/2027</a></li>'
                 f'<li><a href="{UPLOADS}2027/02/Edital-40.pdf">Edital 40/2027 – Departamento de Ciências '
                 'Agrárias</a></li></ul>\n')
        url = f'{PORTAL}{PAGES["agrarias"]}/'
        body = (FIXTURES / 'agrarias.html').read_text().replace('<main>\n', '<main>\n' + newer)
        self.responses = {url: Response(url, body.encode(), 200, {'content-type': 'text/html'})}
        result = self._manifest('agrarias', 7, UPLOADS + '2026/07/Edital-07-Agrarias.pdf')
        self.assertEqual(len(result['entries']), 5)
        self.assertTrue(result['entries'][0]['title'].startswith('3ª Retificação – Edital 07'))

    def test_an_edital_split_over_two_lists_keeps_both_and_its_commission(self):
        result = self._manifest('clinica-medica', 24, UPLOADS + '2026/07/Edital_24_Departamento_de_Clinica_Medica.pdf')
        titles = [row['title'] for row in result['entries']]
        self.assertEqual(len(titles), 6)
        self.assertTrue(titles[3].startswith('Nova Constituição de Comissão'))
        self.assertTrue(result['entries'][3]['url'].startswith('https://unimontes.br/wp-content/uploads/'))
        self.assertEqual(result['entries'][3]['listed_on'], None)
        self.assertTrue(titles[-1].startswith('Edital 24 – Departamento de Clínica Médica'))

    def test_a_page_that_no_longer_lists_the_opening_is_a_gap(self):
        result = self._manifest('computacao', 1, UPLOADS + '2026/06/removed.pdf')
        self.assertEqual((result['entries'], result['gaps']), ([], ['institution_opening_backlink_missing']))
