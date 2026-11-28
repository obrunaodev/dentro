"""Exercise TRF6 progress through the real DOU scan and typed intake verifier."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from urllib.parse import parse_qs, urlsplit

from rebuild.catalog.act_intake import _evidence
from rebuild.core.encoding import canonical, digest
from rebuild.listings.date_range import observe
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.range_trf6_dou_court import ISSUER, MAGISTRATES, identity
from rebuild.listings.range_trf6_dou_progress import ROOT
from rebuild.listings.range_trf6_staff import DOCUMENTS, HOME, MENU, STAFF
from rebuild.listings.test_daily_local_openings import document
from rebuild.listings.test_range_dou_authorizations import ROUTES
from rebuild.listings.test_range_trf6_notices import staff_fixture


DAY = date(2026, 7, 3)
ROOT_ROW = {'id': 'federal-publication-discovery', 'kind': 'publication_discovery_service',
            'scope': 'federal', 'branch': 'publisher'}
PROFILE = {'adapter': 'dou', 'trf6_recruitment_progress': True,
           'hosts': ['www.gov.br', 'www.in.gov.br', 'portal.trf6.jus.br', 'pesquisa.in.gov.br']}
READER = 'https://www.in.gov.br/leiturajornal'
ARTICLE = 'https://www.in.gov.br/web/dou/-/'
UPLOADS = HOME + 'wp-content/uploads/2026/07/'
JUDGE = ('EDITAL DE 2 DE JULHO DE 2026',
         'II CONCURSO PÚBLICO PARA PROVIMENTO DE CARGOS DE JUIZ FEDERAL SUBSTITUTO',
         'ALTERAÇÃO DA DATA DE REALIZAÇÃO DA PROVA ORAL',
         'A Desembargadora Federal altera a data da prova para os candidatos convocados.')
RESULT = ('EDITAL Nº 2123456', 'RESULTADO PRELIMINAR DAS OPÇÕES POR LOCALIDADE',
          'O Presidente do Tribunal Regional Federal da 6ª Região, no uso de suas atribuições e',
          'nos termos do item 7 do Edital 2123400 de Convocação para a realização de opção',
          'de candidatos ao cargo de Técnico Judiciário - Área Administrativa, torna público o resultado.')
PRIOR = ('EDITAL Nº 2123400/2026', 'CONVOCAÇÃO DE CANDIDATOS HABILITADOS',
         'O Presidente do Tribunal Regional Federal da 6ª Região convoca os candidatos ao cargo de',
         'Técnico Judiciário - Área Administrativa, regido pelo Edital nº 7 - TRF da 6ª Região,',
         'de 1 de fevereiro de 2025, para a realização de opção.')
SLUG_JUDGE = 'edital-de-2-de-julho-de-2026-891231111'
SLUG_STAFF = 'edital-n-2123456-891231112'
CLOSURE = 'Este conteúdo não substitui o publicado na versão certificada.'
FLAGS = {'DO1E': False}


def official_copy(lines, slug, *, stamp='03/07/2026', issuer=ISSUER):
    return document(('DIÁRIO OFICIAL DA UNIÃO', f'Publicado em: {stamp} | Edição: 123 | Seção: 3 | Página: 11',
                     f'Órgão: {issuer}', *lines, CLOSURE, ARTICLE + slug))


@unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Poppler is required')
class Trf6ProgressTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.bodies = Path(directory.name)
        self.staff, self.judge = RESULT, JUDGE
        self.staff_owner = ISSUER
        self.page_lines = (*JUDGE, *RESULT)
        self.archive = (
            '<div class="ct-inner-content"><ul><li>'
            f'<a href="{ARTICLE}edital-de-abertura-n-7-de-1-de-fevereiro-de-2026-840000001">'
            'Edital de Abertura nº 7, de 01/02/26</a></li><li>'
            f'<a href="{UPLOADS}magistratura.pdf">Edital de alteração da data de realização '
            'da prova oral - 03/07/26</a></li></ul></div>'
        )
        self.staff_pages = staff_fixture()
        result_row = (f'<li>03/07/2026: EDITAL 2123456 DO RESULTADO PRELIMINAR DAS OPÇÕES POR LOCALIDADES '
                      f'<a href="{UPLOADS}servidores.pdf">PDF</a></li>')
        prior_row = (f'<li>01/07/2026: EDITAL 2123400 DE CONVOCAÇÃO - CARGO DE TÉCNICO JUDICIÁRIO '
                     f'<a href="{UPLOADS}convocacao.pdf">PDF</a></li>')
        self.staff_pages[DOCUMENTS] = self.staff_pages[DOCUMENTS].replace('<ul>', '<ul>' + result_row + prior_row, 1)

    def _network(self, url, _method, _body, _headers, _limit, _deadline, **_options):
        pdfs = {
            UPLOADS + 'magistratura.pdf': official_copy(self.judge, SLUG_JUDGE),
            UPLOADS + 'servidores.pdf': official_copy(self.staff, SLUG_STAFF, issuer=self.staff_owner),
            UPLOADS + 'convocacao.pdf': official_copy(PRIOR, 'edital-2123400-891231110', stamp='01/07/2026'),
        }
        if url in pdfs:
            return Response(url, pdfs[url], 200, {'content-type': 'application/pdf'})
        parsed = urlsplit(url)
        if parsed.hostname == 'pesquisa.in.gov.br':
            raw = document(('Seção 3 Nº 123, sexta-feira, 3 de julho de 2026', *self.page_lines,
                            'autenticidade.html, pelo código 05302026070300011'))
            return Response(url, raw, 200, {'content-type': 'application/pdf'})
        if parsed.path.endswith('/getTags'):
            raw = json.dumps({'serializable': {'jsonObject': FLAGS}}).encode()
            return Response(url, raw, 200, {'content-type': 'application/json'})
        if parsed.hostname == 'www.in.gov.br':
            section = parse_qs(parsed.query).get('secao', ['do1'])[0].upper()
            entries = [{'urlTitle': slug, 'title': lines[0], 'pubDate': '03/07/2026', 'pubName': 'DO3',
                        'editionNumber': '123', 'numberPage': '11', 'hierarchyStr': issuer}
                       for slug, lines, issuer in ((SLUG_JUDGE, JUDGE, ISSUER), (SLUG_STAFF, RESULT, ISSUER),
                           ('edital-de-2-de-julho-de-2026-891231113', JUDGE, ISSUER.replace('6ª', '3ª')))]
            payload = {'dateUrl': '03-07-2026', 'section': section, 'typeNormDay': FLAGS,
                       'jsonArray': entries if section == 'DO3' else []}
            html = ROUTES + '<script id="params" type="application/json">' + json.dumps(payload) + '</script>'
        else:
            html = {ROOT: f'<a href="{READER}">Leia o jornal</a>',
                    HOME: self.staff_pages[HOME],
                    MENU: self.staff_pages[MENU] + f'<a href="{MAGISTRATES}">Magistrados</a>',
                    MAGISTRATES: self.archive, STAFF: self.staff_pages[STAFF],
                    DOCUMENTS: self.staff_pages[DOCUMENTS]}[url]
        return Response(url, html.encode(), 200, {'content-type': 'text/html'})

    def scan(self):
        def make_fetch(*args, **kwargs):
            return OfficialFetch(*args, **kwargs, network=self._network)

        return observe((ROOT_ROW, ROOT, PROFILE, DAY), (DAY, DAY), self.bodies, {}, monotonic() + 30,
                       fetch_class=make_fetch)

    def verify(self, payload, index):
        return _evidence(payload, digest(canonical(payload)), index, self.bodies)

    def test_exact_openings_and_reproducible_intake(self):
        result = self.scan()
        self.assertEqual(result['gaps'], [])
        judge, staff = result['official_acts']
        references = [identity('EDITAL DE ABERTURA Nº 7', '2026-02-01'),
                      identity('EDITAL Nº 7 - TRF DA 6ª REGIÃO', '2025-02-01')]
        self.assertEqual([row['references'] for row in (judge, staff)], [[reference] for reference in references])
        self.assertEqual([row['lifecycle'] for row in (judge, staff)], [None, None])
        self.assertEqual([self.verify(result, index) for index in range(2)], [judge, staff])
        replaced = deepcopy(result)
        replaced['official_acts'][0]['references'] = staff['references']
        with self.assertRaisesRegex(ValueError, 'does not replay exactly'):
            self.verify(replaced, 0)

    def test_copy_issuer_and_certified_body_cannot_be_substituted(self):
        self.staff_owner = ISSUER.replace('6ª', '3ª')
        self.page_lines = (JUDGE[0], 'Outro procedimento do tribunal', *RESULT)
        result = self.scan()
        self.assertEqual(result['official_acts'], [])
        self.assertEqual([gap['publication_id'] for gap in result['gaps']], ['891231111', '891231112'])
        self.assertIn('does not corroborate', result['gaps'][0]['reason'])
        self.assertIn('lacks one copy', result['gaps'][1]['reason'])

    def test_two_competing_magistrate_openings_leave_the_notice_unresolved(self):
        other = (f'<li><a href="{ARTICLE}edital-de-abertura-n-9-de-1-de-janeiro-de-2026-840000002">'
                 'Edital de Abertura nº 9, de 01/01/26</a></li>')
        self.archive = self.archive.replace('</ul>', other + '</ul>')
        result = self.scan()
        staff, = result['official_acts']
        self.assertEqual(staff['references'], [identity('EDITAL Nº 7 - TRF DA 6ª REGIÃO', '2025-02-01')])
        self.assertIn('lacks a unique opening', result['gaps'][0]['reason'])
