"""Approved act originals read from retained storage instead of the live page.

The fixtures are verbatim excerpts, cut at element boundaries, of the originals retained for three contests on iaia
(read 2026-12-07): the PBH concurso page of SUGESP 02/2023 (one portal menu and the concurso item with its first
five documents), the DOE-SP API record of SP-Águas 01/2026 (up to the paragraph printing the FGV address) and the
Diário Municipal article of Maceió 01/2026 (up to the paragraph naming FUNDEPES).
"""

from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase

from rebuild.core.encoding import digest
from rebuild.listings.dossier_event_authority import act_source
from rebuild.listings.dossier_event_discovery import EventFetch, resolve
from rebuild.listings.dossier_event_identity import opening
from rebuild.listings.test_dossier_events import Network
from rebuild.transport.http import SourceFailure


FIXTURES = Path(__file__).with_name('fixtures') / 'act_pages'
PBH = 'https://prefeitura.pbh.gov.br/planejamento/gestao-de-pessoas/oportunidades-de-trabalho/concurso-publico-02-2023'
SP_DOE = ('https://www.doe.sp.gov.br/executivo/secretaria-de-meio-ambiente-infraestrutura-e-logistica/'
          'edital-n-01-2026-2026110913311162268742')
SIGPUB = 'https://www.diariomunicipal.com.br/maceio/materia/302E335F'


class Retained:
    """Content-addressed originals; an absent digest reads as None, like the public store."""

    def __init__(self, *bodies):
        self.objects = {digest(body): body for body in bodies}

    def read(self, checksum):
        return self.objects.get(checksum)


def body(name):
    return (FIXTURES / name).read_bytes()


def act(url, raw):
    return {'source': {'url': url, 'document_digest': digest(raw), 'proof_id': '0' * 64}}


class ActSourceTests(TestCase):
    def setUp(self):
        self.network = Network({})
        directory = self.enterContext(TemporaryDirectory())
        self.fetch = lambda root: EventFetch(root, Path(directory), time.monotonic() + 10, network=self.network)

    def _read(self, url, raw, retained=None):
        fetch = self.fetch(url)
        found = act_source(act(url, raw), Retained(raw) if retained is None else retained, fetch)
        self.assertEqual(self.network.calls, [])
        return found, fetch

    def test_pbh_page_is_read_from_its_concurso_item_only(self):
        raw = body('pbh-sugesp-edital-02-2023.html')
        found, _ = self._read(PBH, raw)
        self.assertEqual((found['url'], found['sha256']), (PBH, digest(raw)))
        self.assertIn('DATA DA PUBLICAÇÃO: 18/07/2023', found['text'])
        self.assertNotIn('Barreiro', found['text'])
        self.assertEqual(len(found['hrefs']), 20)
        self.assertIn('https://dom-web.pbh.gov.br/visualizacao/ato/494249', found['hrefs'])

    def test_a_pbh_page_without_exactly_one_concurso_item_is_unrecognized(self):
        page = body('pbh-sugesp-edital-02-2023.html')
        start, end = page.index(b'<div class="view view-view-noticia-pbh'), page.rindex(b'</body>')
        for raw in (page.replace(b'view-id-view_noticia_pbh', b'view-id-view_outra'),
                    page[:end] + page[start:end] + page[end:]):
            with self.assertRaisesRegex(SourceFailure, 'approved_act_page_content_unrecognized'):
                self._read(PBH, raw)

    def test_sp_doe_api_record_is_read_for_the_public_page_it_names(self):
        found, _ = self._read(SP_DOE, body('sp-doe-sp-aguas-edital-01-2026.json'))
        self.assertIn('executado sob a responsabilidade da Fundação Getulio Vargas', found['text'])
        self.assertIn('https://conhecimento.fgv.br/concursos/spaguas26', found['text'])

    def test_an_sp_doe_record_of_another_page_is_rejected(self):
        with self.assertRaisesRegex(SourceFailure, 'approved_act_original_identity_mismatch'):
            self._read(SP_DOE.replace('edital-n-01', 'edital-n-02'), body('sp-doe-sp-aguas-edital-01-2026.json'))

    def test_sigpub_article_text_is_read(self):
        found, _ = self._read(SIGPUB, body('sigpub-maceio-edital-01-2026.html'))
        self.assertIn('Fundação Universitária de Desenvolvimento de Extensão e Pesquisa – FUNDEPES',
                      found['text'])
        self.assertEqual(found['hrefs'], [])

    def test_an_unretained_original_requests_nothing(self):
        with self.assertRaisesRegex(SourceFailure, 'approved_act_original_unavailable'):
            self._read(PBH, body('pbh-sugesp-edital-02-2023.html'), retained=Retained())

    def test_a_page_of_an_unrecognized_publisher_is_unsupported(self):
        with self.assertRaisesRegex(SourceFailure, 'approved_act_referral_representation_unsupported'):
            self._read('https://www.example.gov.br/edital', b'<html><body><p>Edital</p></body></html>')

    def test_a_retained_appointment_can_parent_the_links_it_prints(self):
        raw = body('sigpub-maceio-edital-01-2026.html')
        fetch = self.fetch(PBH)
        act_source(act(SIGPUB, raw), Retained(raw), fetch)
        self.assertEqual(self.network.calls, [])
        self.assertIn(SIGPUB, fetch.seen)
        self.assertIn(SIGPUB, fetch.routes)

    def test_an_organizer_without_a_reader_stays_pending_without_requests(self):
        raw = body('sp-doe-sp-aguas-edital-01-2026.json')
        fetch = self.fetch(SP_DOE)
        source = act_source(act(SP_DOE, raw), Retained(raw), fetch)
        expected = opening('Agência de Águas do Estado de São Paulo - SP-Águas', '1/2026', '2026-11-10', SP_DOE)
        proof = resolve(expected, source, fetch)
        self.assertEqual((proof['state'], proof['issue']), ('pending', 'organizer_destination_missing'))
        self.assertIn('https://conhecimento.fgv.br/concursos/spaguas26', [edge['url'] for edge in proof['referrals']])
        self.assertEqual(self.network.calls, [])
