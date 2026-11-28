"""Exercise bounded TRF6 inventory and supplemental court document proof."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest

from rebuild.core.encoding import digest
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.range_trf6_notices import HOME, LEGACY_NOTICES, LIBRARY_HOSTS, NOTICES, PUBLICATIONS, scan_trf6_notices
from rebuild.listings.range_trf6_staff import DOCUMENTS, MENU, STAFF
from rebuild.listings.test_daily_local_openings import document


CHARTER = HOME + 'carta-de-servicos-trf6/'
ARCHIVE = 'https://portal.trf1.jus.br/dspace/handle/123/'
WINDOW = (date(2025, 2, 8),) * 2
OPENING = 'Edital n. 7, de 1 de fevereiro de 2025'
OPENING_ACT = 'EDITAL Nº 7 – TRF DA 6ª REGIÃO, DE 1 DE FEVEREIRO DE 2025'
ROLES = 'Analista Judiciário e Técnico Judiciário'
COMPETITION = f'Concurso Público para formação de cadastro de reserva em cargos de {ROLES}'
SCOPE = 'Quadro de Pessoal da Justiça Federal de 1º e 2º Graus'
OPENING_DESCRIPTION = f'Edital do II {COMPETITION} do {SCOPE}.'
PRIMARY = ARCHIVE + '107'
BITSTREAM = 'https://portal.trf1.jus.br/dspace/bitstream/123/107/1/original.pdf'
ALTERNATE = HOME + 'wp-content/uploads/recruitment/opening.pdf'


def row(stamp, handle, title=None, description='', *, target=None):
    return (f'<tr><td>{stamp}</td><td><a href="{target or ARCHIVE + str(handle)}">'
            f'{title or f"Edital n. {handle}"}</a><br>{description}</td></tr>')


def table(*rows, figure=True):
    html = '<table><tr><td>Data da Publicação</td><td>Ato</td></tr>' + ''.join(rows) + '</table>'
    return f'<figure class="wp-block-table">{html}</figure>' if figure else html


def pdf_opening(*, act=OPENING_ACT, issuer='Tribunal Regional Federal da 6ª Região', decision=None):
    decision = decision or f'torna pública a realização de {COMPETITION} do {SCOPE} da 6ª Região, mediante as condições.'
    return document(('DIÁRIO OFICIAL DA UNIÃO', 'Publicado em: 03/02/2025 | Edição: 23 | Seção: 3 | Página: 5',
                     f'Órgão: Poder Judiciário/{issuer}', act, f'2º {COMPETITION}',
                     'O Presidente do Tribunal Regional Federal da 6ª Região, no uso de suas atribuições,', decision),
                    ('Anexos do edital',))


def staff_fixture():
    return {
        HOME: f'<a href="{CHARTER}">Carta de Serviços</a><a href="{MENU}">Concursos</a>',
        MENU: f'<a href="{STAFF}">Servidores</a>',
        STAFF: (f'<div class="ct-inner-content"><p>2º {COMPETITION} do {SCOPE} da 6ª Região</p>'
                f'<a href="{DOCUMENTS}">Editais e demais documentos do concurso</a></div>'),
        DOCUMENTS: (
            '<html><head><title>Editais e demais documentos do 2º Concurso Público TRF6 - JUSTIÇA FEDERAL</title></head>'
            f'<body><div class="ct-inner-content"><ul><li>04/02/2025: {OPENING_ACT}'
            f'<ul><li><a href="{ALTERNATE}">Formato PDF</a></li></ul></li></ul></div></body></html>'
        ),
        PRIMARY: (403, b''),
        ALTERNATE: pdf_opening(),
        NOTICES: table(row('10/02/2025', 101), row('08/02/2025', 107, OPENING, OPENING_DESCRIPTION),
                       row('01/02/2025', 109)),
    }


class Trf6NoticeTests(unittest.TestCase):
    def setUp(self):
        self.pages = {
            HOME: f'<a href="{CHARTER}">Carta de Serviços</a>',
            CHARTER: f'<a href="{PUBLICATIONS}">Publicações</a>',
            PUBLICATIONS: f'<a href="{NOTICES}">Atos Administrativos Editais</a>',
            LEGACY_NOTICES: table(row('07/02/2025', 104, 'Edital Diger'), figure=False),
        }
        self.receipts = []
        self.bodies = {}

    def observe(self, window=WINDOW, *, version=2):
        def network(url, _method, _body, _headers, _limit, _deadline, **_options):
            value = self.pages[url]
            status, value = value if isinstance(value, tuple) else (200, value)
            raw = value.encode() if isinstance(value, str) else value
            mime = 'application/pdf' if url.endswith('.pdf') else 'text/html; charset=utf-8'
            return Response(url, raw, status, {'content-type': mime})

        with TemporaryDirectory() as folder:
            directory = Path(folder)
            fetch = OfficialFetch(HOME, {'hosts': LIBRARY_HOSTS | {'portal.trf6.jus.br'}},
                                  directory, monotonic() + 60, network=network)
            result = {'archive_coverage': [], 'publications': [], 'gaps': [], 'editions': []}
            scan_trf6_notices(fetch(HOME), window, fetch, result, inventory_version=version)
            self.receipts = fetch.receipts
            self.bodies = {path.name: path.read_bytes() for path in directory.iterdir()}
        return result

    def test_unordered_compact_date_duplicates_and_outside_malformed_links(self):
        compact = row('08/022025', 102)
        self.pages[NOTICES] = table(row('05/02/2025', 101), compact, row('07/02/2025', 103), compact,
                                    row('09/02/2025', 108, target='https://portal.trf6.jus.br/wrong-link'))
        result = self.observe()
        index, = result['archive_coverage']
        self.assertEqual((index['status'], index['rows'], index['unqualified_rows']), ('qualified', 3, 0))
        self.assertEqual(index['date_bounds'], ['2025-02-05', '2025-02-09'])
        lead, = result['publications']
        self.assertEqual((lead['title'], lead['date'], lead['url']), ('Edital n. 102', '2025-02-08', ARCHIVE + '102'))
        self.assertEqual([(entry['url'], entry['parent']) for entry in self.receipts],
                         [(HOME, None), (CHARTER, HOME), (PUBLICATIONS, CHARTER), (NOTICES, PUBLICATIONS)])
        legacy, = self.observe(version=1)['archive_coverage']
        self.assertEqual((legacy['status'], legacy['rows'], legacy['unqualified_rows']), ('partial', 2, 3))
        self.assertNotIn('inventory_version', legacy)

    def test_invalid_dates_in_window_bad_links_and_conflicting_duplicates_leave_gaps(self):
        self.pages[NOTICES] = table(row('05/02/2025', 101), row('10/02/2025', 103),
                                    row('08/02/2025', 102), row('08/02/2025', 102, 'Conflicting act'),
                                    row('30/022025', 105), row('8/02/2025', 106),
                                    row('08/02/2025', 107, target=HOME + 'wrong-link'))
        result = self.observe()
        index, = result['archive_coverage']
        self.assertEqual((index['status'], index['rows'], index['unqualified_rows']), ('partial', 2, 4))
        self.assertEqual(result['publications'], [])

    def test_blank_date_needs_unique_exact_legacy_corroboration(self):
        self.pages[NOTICES] = table(row('10/02/2025', 103), row('08/02/2025', 102), row('05/02/2025', 101),
                                    row('', 104, 'Edital Diger', 'Descrição do ato'))
        result = self.observe()
        index, = result['archive_coverage']
        self.assertEqual((index['status'], index['unqualified_rows']), ('partial', 1))
        self.assertEqual([lead['url'] for lead in result['publications']], [ARCHIVE + '102'])
        match = row('08/02/2025', 104, 'Edital Diger', 'Descrição do ato')
        self.pages[LEGACY_NOTICES] = table(match, row('07/02/2025', 104, 'Edital Diger', 'Descrição do ato'),
                                          figure=False)
        self.assertEqual(self.observe()['archive_coverage'][0]['unqualified_rows'], 1)
        differing_primary_date = row('09/02/2025', 102)
        self.pages[LEGACY_NOTICES] = table(match, match, differing_primary_date, figure=False)
        result = self.observe()
        index, = result['archive_coverage']
        self.assertEqual(index['date_corroboration']['recovered_rows'], 1)
        self.assertEqual(index['date_corroboration']['date_disagreements'], [
            {'url': ARCHIVE + '102', 'primary_date': '2025-02-08', 'corroborating_date': '2025-02-09'}
        ])
        self.assertEqual([lead['date'] for lead in result['publications']], ['2025-02-08', '2025-02-08'])
        self.assertEqual(index['unqualified_rows'], 1)
        self.assertEqual(index['status'], 'partial')

    def test_retains_verified_pdf_and_separate_dates_from_all_sources(self):
        self.pages.update(staff_fixture())
        result = self.observe()
        lead, = result['publications']
        evidence = lead['alternative_document']
        self.assertEqual((lead['url'], lead['date'], evidence['url']), (PRIMARY, '2025-02-08', ALTERNATE))
        self.assertEqual((evidence['act_date'], evidence['staff_publication_date'], evidence['pdf_publication_date']),
                         ('2025-02-01', '2025-02-04', '2025-02-03'))
        self.assertEqual((evidence['act_number'], evidence['competition_number'], evidence['pages']), (7, 2, 2))
        self.assertEqual(evidence['sha256'], digest(self.pages[ALTERNATE]))
        self.assertEqual(evidence['original_route'], {'item_url': PRIMARY, 'item_status': 403})
        self.assertEqual([(entry['parent'], entry['status']) for entry in self.receipts if entry['url'] == PRIMARY],
                         [(NOTICES, 403)])
        self.assertEqual(result['gaps'], [])

    def test_dspace_item_and_bitstream_are_independent_observations(self):
        self.pages.update(staff_fixture())
        self.pages[PRIMARY] = f'<a href="{BITSTREAM}">Visualizar/Abrir</a>'
        self.pages[BITSTREAM] = (403, b'')
        result = self.observe()
        evidence = result['publications'][0]['alternative_document']
        self.assertEqual(evidence['original_route'], {
            'item_url': PRIMARY, 'item_status': 200, 'item_sha256': digest(self.pages[PRIMARY].encode()),
            'bitstream_url': BITSTREAM, 'bitstream_status': 403,
        })
        self.assertEqual([(entry['parent'], entry['status']) for entry in self.receipts if entry['url'] == BITSTREAM],
                         [(PRIMARY, 403)])

    def test_rejects_wrong_issuer_dateline_opening_and_unrooted_link(self):
        self.pages.update(staff_fixture())
        replacements = (
            (ALTERNATE, pdf_opening(issuer='Tribunal Regional Federal da 1ª Região')),
            (ALTERNATE, pdf_opening(act=OPENING_ACT.replace('1 DE FEVEREIRO', '2 DE FEVEREIRO'))),
            (ALTERNATE, pdf_opening(decision='Homologa o resultado final do concurso.')),
            (DOCUMENTS, self.pages[DOCUMENTS].replace('Nº 7', 'Nº 17')),
            (DOCUMENTS, self.pages[DOCUMENTS].replace(ALTERNATE, 'https://example.org/other.pdf')),
            (STAFF, self.pages[STAFF].replace('2º Concurso', '3º Concurso')),
            (HOME, self.pages[HOME].replace(MENU, STAFF)),
        )
        for url, body in replacements:
            with self.subTest(url=url):
                before, self.pages[url] = self.pages[url], body
                result = self.observe()
                self.pages[url] = before
                self.assertNotIn('alternative_document', result['publications'][0])
                self.assertEqual(len(result['gaps']), 1)
