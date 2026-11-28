"""Exercise the official court-to-dossier edges, published dates, and organizer boundary."""
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from rebuild.listings.range_court_dspace import DIRECTORY_ROOT, scan_court_dspace
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response, SourceFailure
from rebuild.listings.range_trt10_organizer import API, CDN, SCRIPT_MARKERS, _registration
from rebuild.listings.range_trt10_recruitment import KIND, _allocation, _notice_identity


ISSUER = 'Tribunal Regional do Trabalho da 10ª Região'
MEMBER = DIRECTORY_ROOT + 'tribunal-regional-do-trabalho-da-10a-regiao-trt10/'
HOME = 'https://www.trt10.jus.br/'
TRANSPARENCY = HOME + 'transparencia/'
CONTESTS = HOME + 'institucional/?pagina=concursos.php&idTRT10M=21'
STAFF = HOME + 'institucional/?pagina=concursos/concurso_servidores.php&idTRT10M=22'
DOSSIER = HOME + 'institucional/concursos/?pagina=teste_pessoal/index.php'
NOTICES = HOME + 'docsweb/institucional/concursos/teste_pessoal/'
GAZETTE = 'https://www.in.gov.br/web/dou/-/edital-teste-1234'
EVENT = 'https://www.cebraspe.org.br/concursos/EXEMPLO_25'
SCRIPT = 'https://www.cebraspe.org.br/concursos/static/js/main.0123abcd.chunk.js'
DETAILS = API + '/EXEMPLO_25'
ORGANIZER_DOCS = CDN + 'concursos/EXEMPLO_25/arquivos/'
NORMAS = HOME + 'normas/'
RESTRICTED = 'https://atosnormativos.trt10.jus.br/?idTRT10M=23'
PROFILE = {'court_repository': 'normative', 'staff_recruitment_archive': True, 'hosts': ['www.cnj.jus.br'],
           'directory_block': 'directory', 'territory': 'DF', 'jurisdiction_uf': '53'}

CERTIFICATE = ('Certidão de Julgamento - 654321\n'
               '0001234-56.2025.5.10.8000 - Provimento de Cargos\n'
               'Data da Sessão: 15/01/2025\nDispositivo:\nO Tribunal Pleno decidiu autorizar a abertura de concurso '
               'público para provimento de cargos do quadro de pessoal do TRT10.\nPresentes: Pleno.')
OPENING = (f'{ISSUER}\nEDITAL Nº 1 – TRT 10ª REGIÃO, DE 1 DE JULHO DE 2025\n'
           'Torna pública a realização de concurso público. O concurso será executado pelo Centro Brasileiro de Pesquisa.\n'
           '2 DOS CARGOS\nCARGO 1: ANALISTA JUDICIÁRIO – ESPECIALIDADE: TECNOLOGIA DA INFORMAÇÃO\n'
           'REQUISITOS: diploma.\n3 DOS REQUISITOS\n4 DAS VAGAS\nCargo 1: Analista Judiciário – Especialidade:\nTecnologia da Informação\n'
           'Distrito Federal * * * *\n* Cadastro de reserva.\n4.2 O provimento será posterior.')
RESULT = (f'Diário Oficial da União\nPublicado em: 06/08/2025 | Seção: 3\n{ISSUER}\n'
          'EDITAL Nº 5 – TRT 10ª REGIÃO, DE 4 DE AGOSTO DE 2025')
FOLLOWUP = f'{ISSUER}\nEDITAL Nº 7 – TRT 10ª REGIÃO, DE 7 DE AGOSTO DE 2025\nConvoca os candidatos habilitados.'


def _link(url, label):
    return f'<a href="{url.replace("&", "&amp;")}">{label}</a>'


def _dossier(notice):
    call = HOME + 'institucional/concursos/teste_pessoal/documento.php?ano=0&sequencial=7&id=42'
    normative_document = 'https://atosnormativos.trt10.jus.br/atosnormativos/api/documento/documentopdf/999'
    return ('<div><h1>Concurso Público para Analista Judiciário</h1><ul>'
            '<li><strong>1 - Autorização do Concurso e constituição da Comissão</strong></li><ul><li>'
            + '15/01/2025 - ' + _link(NOTICES + 'certidao.pdf', 'Ato Autorizador do Concurso') + '</li></ul>'
            '<li><strong>3 - Editais e Comunicados</strong></li><ul><li>'
            + _link(GAZETTE, 'Edital nº 1 - Abertura do concurso') + '</li><li>'
            + _link(notice, 'Edital nº 5 - Resultado final') + '</li><li>'
            + _link(EVENT, 'Página do Cebraspe') + '</li></ul>'
            '<li><strong>5 - Homologação</strong></li><ul>'
            + _link(normative_document, 'Ato de Homologação') + '</ul>'
            '<li><strong>11 - Quadros e Listas de Nomeados - 2025</strong></li><li>'
            + _link(call, 'Quadro de Convocados - Analista Judiciário - Tecnologia da Informação - DF')
            + '</li></ul></div>')


def _event_record(slug='EXEMPLO_25'):
    files = []
    for filename, title in (('original.pdf', 'Edital nº 1 – Abertura'),
                            ('atualizado.pdf', 'Edital nº 1 – Abertura – Atualizado'),
                            ('extra.pdf', 'Edital nº 7 – Convocação de candidata')):
        files.append({'nomeArquivo': filename, 'descricaoArquivo': title, 'dataArquivo': '08/08/2025 10:00',
                      'isDataValid': True, 'isGuid': False})
    return json.dumps({'eventoURL': slug, 'eventoTipo': 'concursos', 'eventoNomeCompleto': ISSUER,
                       'eventoStatus': 'Encerrado', 'isInscricaoAberta': False, 'arquivosEdital': files,
                       'periodoInscricao': 'De 02/07/2025 até 15/07/2025 às 18:00, horário oficial de Brasília/DF'})


def _fixtures(notice, slug):
    return {
        DIRECTORY_ROOT: ('text/html', '<div class="directory"><h4>Tribunais Regionais do Trabalho:</h4>'
                         '<div class="col-sm-4">' + _link(MEMBER, ISSUER + ' (TRT10)')
                         + '<span>(DF e TO)</span></div></div>'),
        MEMBER: ('text/html', '<ul class="elementor-icon-list-items"><li>'
                 + _link(HOME, '<i class="fa-atlas"></i>Portal') + '</li></ul>'),
        HOME: ('text/html', _link(TRANSPARENCY, 'Transparência') + _link(NORMAS, 'Legislação')),
        TRANSPARENCY: ('text/html', _link(CONTESTS, 'Concursos Públicos')),
        CONTESTS: ('text/html', _link(STAFF, 'Concurso para Servidor')),
        STAFF: ('text/html', '<div><h1>Concursos para Servidor</h1>'
                + _link(DOSSIER, 'Concurso Público para Analista Judiciário - 2025') + '</div>'),
        DOSSIER: ('text/html', _dossier(notice)),
        NOTICES + 'certidao.pdf': ('application/pdf', CERTIFICATE),
        NOTICES + 'resultado.pdf': ('application/pdf', RESULT),
        EVENT: ('text/html', '<script src="/concursos/static/js/main.0123abcd.chunk.js"></script>'),
        SCRIPT: ('text/javascript', '\n'.join(SCRIPT_MARKERS)),
        DETAILS: ('application/json', _event_record(slug)),
        ORGANIZER_DOCS + 'original.pdf': ('application/pdf', OPENING),
        ORGANIZER_DOCS + 'extra.pdf': ('application/pdf', FOLLOWUP),
        NORMAS: ('text/html', _link(RESTRICTED, 'Atos Normativos')),
    }


class Trt10RecruitmentTests(unittest.TestCase):
    def test_caption_does_not_supply_lifecycle_evidence(self):
        record = {'number': 7, 'title': 'Edital nº 7/2025 – Convocação', 'number_year': 2025}
        text = FOLLOWUP.replace('Convoca os candidatos habilitados.', 'Divulga o resultado final.')
        self.assertEqual(_notice_identity(text, record, ISSUER)[1], 'notice')
        with self.assertRaisesRegex(SourceFailure, 'identity_unverified'):
            _notice_identity(text.replace('2025', '2004'), record, ISSUER)
    def test_allocation_same_number_cannot_change_role(self):
        mismatched = OPENING.replace('Cargo 1: Analista Judiciário – Especialidade:\nTecnologia da Informação',
                                     'Cargo 1: Médico')
        with self.assertRaisesRegex(SourceFailure, 'allocations_unverified'):
            _allocation([mismatched])

    def test_location_columns_can_interrupt_wrapped_title(self):
        text = OPENING.replace('Tecnologia da Informação\nDistrito Federal * * * *',
                               'Distrito Federal * * * *\nTecnologia da Informação')
        self.assertEqual(_allocation([text]), _allocation([OPENING]))
    def run_source(self, notice=NOTICES + 'resultado.pdf', slug='EXEMPLO_25'):
        pages = _fixtures(notice, slug)

        def network(url, method, body, headers, limit, deadline, **options):
            if url in (GAZETTE, RESTRICTED):
                return Response(url, b'', 403, {})
            medium, value = pages[url]
            return Response(url, value.encode(), 200, {'content-type': medium})

        window = (date(2025, 8, 4), date(2025, 8, 8))
        with TemporaryDirectory() as folder, patch(
                'rebuild.listings.range_trt10_recruitment._pdf_text',
                side_effect=lambda raw, deadline: [raw.decode()]):
            fetch = OfficialFetch(DIRECTORY_ROOT, PROFILE, Path(folder), time.monotonic() + 30, network=network)
            result = scan_court_dspace(DIRECTORY_ROOT, window, fetch, PROFILE, fetch.deadline)
        return result, fetch.receipts

    def test_links_dossier_and_exact_opening_while_preserving_publication_gaps(self):
        result, receipts = self.run_source()
        index, dossier = result['archive_coverage']
        self.assertEqual((index['kind'], index['dossier_urls']), (KIND, [DOSSIER]))
        edges = {(row['url'], row['parent']): row['status'] for row in receipts}
        self.assertEqual(edges[DOSSIER, STAFF], 200)
        self.assertEqual(edges[DETAILS, SCRIPT], 200)
        self.assertEqual(edges[RESTRICTED, NORMAS], 403)
        self.assertFalse(any('/documentopdf/' in row['url'] for row in receipts))
        self.assertFalse(any('atualizado' in row['url'] for row in receipts))

        self.assertEqual(dossier['status'], 'partial')
        self.assertEqual(dossier['registration']['status'], 'registration_closed')
        self.assertEqual(dossier['registration']['closes_at'], '2025-07-15T18:00')
        self.assertTrue(dossier['homologation_listed'])
        self.assertEqual(dossier['acts'][0]['identifier'], '654321')
        self.assertEqual(dossier['acts'][0]['decided_on'], '2025-01-15')
        self.assertEqual(dossier['calls'][0]['kind'], 'historical_call_list')
        self.assertIn('Tecnologia da Informação - DF', dossier['calls'][0]['title'])
        original, followup = dossier['notices'][-2:]
        self.assertEqual((original['document_stage'], followup['document_stage']), ('opening', 'call'))
        self.assertEqual(original['opening_allocations'], [{
            'cargo': 1, 'title': 'ANALISTA JUDICIÁRIO – ESPECIALIDADE: TECNOLOGIA DA INFORMAÇÃO',
            'uf': 'DF', 'original_allocation': 'reserve_only'}])
        self.assertEqual(followup['signed_on'], '2025-08-07')
        self.assertNotIn('published_on', followup)
        self.assertEqual([(p['date'], p['date_origin']) for p in result['publications']],
                         [('2025-08-06', 'printed_dou_publication')])
        self.assertFalse(result['official_acts'])
        self.assertIn(('dossier_notice', 'http_403'), {(g.get('stage'), g['reason']) for g in result['gaps']})

    def test_expired_organizer_deadline_cannot_support_open_registrations(self):
        event = json.loads(_event_record())
        event.update(eventoStatus='Abertura', isInscricaoAberta=True,
                     periodoInscricao='De 02/07/2005 até 15/07/2005 às 18:00, horário oficial de Brasília/DF')
        self.assertEqual(_registration(event)['status'], 'unverified')

    def test_rejects_unrelated_notice_origin_before_acquisition(self):
        url = 'https://other.example.org/resultado.pdf'
        result, receipts = self.run_source(notice=url)
        self.assertFalse(any(row['url'] == url for row in receipts))
        self.assertTrue(any(g['reason'] == 'trt10_recruitment_notice_scope_unverified' for g in result['gaps']))

    def test_preserves_court_notices_when_organizer_payload_is_for_another_event(self):
        result, receipts = self.run_source(slug='OUTRO_25')
        dossier = result['archive_coverage'][1]
        self.assertEqual(dossier['registration']['status'], 'unverified')
        self.assertEqual([row['number'] for row in dossier['notices']], [1, 5])
        self.assertEqual(dossier['acts'][0]['status'], 'authenticated_copy')
        self.assertFalse(any(row['url'].startswith(CDN) for row in receipts))
        self.assertTrue(any(g['reason'] == 'trt10_organizer_event_identity_unverified' for g in result['gaps']))
