"""IFMG self-run events, from portal.concursos.ifmg.edu.br pages saved on 2026-12-06.

The listing fixture keeps the portal's tab structure with six of its 186 concurso cards verbatim, including two
selections numbered 01/2026 and one numbered 101/2026; the concurso fixture keeps the heading and the whole
"ARQUIVOS DISPONÍVEIS" tab of edital 374/2025.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase

from rebuild.blind.handoff import _StaticHandoffHTML
from rebuild.core.encoding import digest
from rebuild.listings import dossier_ifmg as ifmg
from rebuild.listings.dossier_event_discovery import EventFetch, resolve
from rebuild.listings.dossier_event_identity import opening
from rebuild.listings.dossier_events import read_directories
from rebuild.listings.dossier_manifest import initial_routes, manifest
from rebuild.listings.test_dossier_events import Network
from rebuild.transport.http import Response


FIXTURES = Path(__file__).with_name('fixtures') / 'ifmg'
PORTAL = 'https://portal.concursos.ifmg.edu.br/'
LISTING = PORTAL + 'edital'
CONCURSO = PORTAL + 'edital/ver/47'
ISSUER = 'Instituto Federal de Educação, Ciência e Tecnologia de Minas Gerais'
GAZETTE = 'https://www.in.gov.br/web/dou/-/edital-n-374/2025-629473839'
# Item 1.1 of the approved DOU edital, as the stored source text prints it.
REFERRAL = ('a que se refere este Edital será realizado pelo IFMG, regido por este documento, seus anexos e '
            'eventuais retificações, que estarão disponíveis no portal do IFMG, no endereço '
            'https://portal.concursos.ifmg.edu.br/')


def page(url, body):
    return Response(url, body.encode(), 200, {'content-type': 'text/html; charset=UTF-8'})


def fixture(name):
    return (FIXTURES / f'{name}.html').read_text(encoding='utf-8')


def portal(**changed):
    pages = {LISTING: fixture('edital'), CONCURSO: fixture('ver-47'), **changed}
    return {url: page(url, body) for url, body in pages.items()}


class IfmgEventTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.entries = read_directories(Path(__file__).with_name('dossier_event_directories.json'))

    def _resolve(self, edital='374/2025', text=REFERRAL, responses=None):
        expected = opening(ISSUER, edital, '2025-05-14', GAZETTE)
        source = {'url': GAZETTE, 'sha256': digest(text.encode()), 'text': text, 'hrefs': ()}
        network = Network(portal() if responses is None else responses)
        fetch = EventFetch(GAZETTE, self.directory, time.monotonic() + 10, network=network)
        return resolve(expected, source, fetch, directories=self.entries), network.calls

    def test_the_concurso_page_repeating_the_opening_is_the_event(self):
        proof, calls = self._resolve()
        self.assertEqual(proof['state'], 'resolved')
        self.assertEqual({key: proof['event'][key] for key in ('organizer', 'reader', 'id', 'url', 'title')},
                         {'organizer': 'institution', 'reader': 'ifmg', 'id': 47, 'url': CONCURSO,
                          'title': 'VER Concurso Público - TAEs 374/2025 INSTITUTO FEDERAL DE MINAS GERAIS'})
        self.assertEqual(calls, [LISTING, CONCURSO])
        self.assertEqual([item['url'] for item in proof['event']['receipts']], [LISTING, CONCURSO])

    def test_an_edital_that_does_not_print_the_portal_requests_nothing(self):
        proof, calls = self._resolve(text=REFERRAL.replace('https://portal.concursos.ifmg.edu.br/', 'o portal'))
        self.assertEqual((proof['state'], proof['issue'], calls),
                         ('pending', 'institution_portal_referral_missing', []))

    def test_a_number_two_campuses_share_is_ambiguous(self):
        proof, calls = self._resolve('1/2026')
        self.assertEqual((proof['issue'], calls), ('institution_opening_ambiguous', [LISTING]))

    def test_an_unlisted_number_is_pending(self):
        proof, calls = self._resolve('999/2025')
        self.assertEqual((proof['issue'], calls), ('institution_opening_unlisted', [LISTING]))

    def test_a_longer_number_ending_in_the_same_digits_is_another_concurso(self):
        listing = _StaticHandoffHTML(fixture('edital'))
        self.assertEqual(ifmg._concurso(listing, LISTING, opening(ISSUER, '101/2026', '2026-03-02', GAZETTE)),
                         PORTAL + 'edital/ver/125')
        self.assertEqual(ifmg._identities('Processo Seletivo - 101/2026, 123456/2026'), {(101, 2026)})

    def test_a_concurso_page_naming_another_edital_is_pending(self):
        heading = fixture('ver-47').replace('374/2025 INSTITUTO', '375/2025 INSTITUTO')
        proof, _ = self._resolve(responses=portal(**{CONCURSO: heading}))
        self.assertEqual(proof['issue'], 'institution_opening_label_mismatch')


class IfmgInventoryTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))

    def _manifest(self, responses=None):
        expected = opening(ISSUER, '374/2025', '2025-05-14', GAZETTE)
        event = {'organizer': 'institution', 'reader': 'ifmg', 'id': 47, 'url': CONCURSO, 'title': 'TAEs',
                 'receipts': []}
        routes = initial_routes(event)
        self.assertEqual(routes, [{'tab': 'parent_references', 'page': 1}, {'tab': 'documents', 'page': 1}])
        network = Network(portal() if responses is None else responses)
        result = manifest({'opening': expected._asdict(), 'event': event}, routes[1], self.directory,
                          time.monotonic() + 10, network)
        self.assertEqual(network.calls, [CONCURSO])
        return result

    def test_every_file_row_is_listed_with_its_printed_date(self):
        result = self._manifest()
        rows = result['entries']
        self.assertEqual((len(rows), result['gaps']), (39, []))
        self.assertEqual(rows[0], {
            'title': 'Edital 374-2025 consolidado, retificações e homologação - Versão DOU',
            'listed_on': '2025-10-31', 'format': 'pdf',
            'url': 'https://concursos.ifmg.edu.br/arquivo.php?file=edital/1/47/44f73f8bf21d486a6df40389952e799c.pdf'})
        self.assertEqual((rows[-1]['title'], rows[-1]['listed_on']),
                         ('Edital 374/2025 - Concurso Público - TAE - Nível E', '2025-05-13'))
        self.assertTrue(all(row['format'] == 'pdf' and row['listed_on'] for row in rows))
        self.assertEqual(result['parent']['url'], CONCURSO)

    def test_a_file_of_another_concurso_or_host_is_a_row_gap(self):
        body = fixture('ver-47').replace('file=edital/1/47/9447d057', 'file=edital/1/46/9447d057').replace(
            'https://concursos.ifmg.edu.br/arquivo.php?file=edital/1/47/538a2e7e',
            'https://example.org/arquivo.php?file=edital/1/47/538a2e7e')
        rows = self._manifest(portal(**{CONCURSO: body}))['entries']
        self.assertEqual([(row['title'], row['issue']) for row in rows if 'issue' in row], [
            ('Homologação do Resultado Final', 'unqualified_attachment_host'),
            ('Resultado Preliminar Final', 'unqualified_attachment_host')])

    def test_a_page_that_now_names_another_edital_is_a_gap(self):
        heading = fixture('ver-47').replace('374/2025 INSTITUTO', '375/2025 INSTITUTO')
        result = self._manifest(portal(**{CONCURSO: heading}))
        self.assertEqual((result['entries'], result['gaps']), ([], ['institution_opening_label_mismatch']))
