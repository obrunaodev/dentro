"""Exercise the retained publication paths and their exact article boundaries."""
from base64 import b64encode
from copy import deepcopy
from io import BytesIO
import unittest
from urllib.parse import urlencode

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from rebuild.core.encoding import canonical, digest
from rebuild.listings import daily_bh_gazette, daily_local_openings as local
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.range_pbh_recruitment import ARCHIVE, HOME, MAX_DATE, MIN_DATE, MODE
from rebuild.listings.test_range_gazettes import bh_edition, bh_list
from rebuild.listings.test_range_pbh_recruitment import COMPANY, CONTEST_MODE, FILE, LINK, attachment, detail, index


DAY = '2025-03-21'
HEADING = 'EDITAL Nº 3, DE 20 DE MARÇO DE 2025'
AGENCY = 'Empresa Municipal - PRODABEL'


def document(*pages):
    writer = PdfWriter()
    for lines in pages:
        page = writer.add_blank_page(600, 820)
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({
            NameObject('/F1'): DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica'),
                NameObject('/Encoding'): NameObject('/WinAnsiEncoding')})})})
        stream = DecodedStreamObject()
        text = '\nT* '.join(f'({line}) Tj' for line in lines)
        stream.set_data(f'BT /F1 9 Tf 13 TL 35 800 Td {text} ET\n'.encode('cp1252'))
        page.replace_contents(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def receipt(url, parent, raw):
    return {'url': url, 'parent': parent, 'status': 200, 'method': 'GET', 'bytes': len(raw), 'sha256': digest(raw)}


def source(root, adapter, url):
    return {'root': {'id': root}, 'adapter': adapter, 'root_url': url, 'day': DAY, 'state': 'partial'}


def mg_fixture(with_marker=True, *, publisher_heading=False, prior=(), declaration=None, publication_id='4634021'):
    def page(number, *lines):
        return (f'{number} - Diário do Executivo - 21 de Março de 2025', *lines,
                'Documento assinado eletronicamente com fundamento no Decreto',
                f'A autenticidade pode ser verificada, sob o número 3202503210149{number}.')

    heading = ('Fundação Municipal Permanente - FMP', 'EDITAL SGP/FMP Nº 03/2025',
               'CONCURSO PÚBLICO PARA PROVIMENTO DE CARGOS PERMANENTES') if publisher_heading else (
               'CONCURSO PÚBLICO PARA PROVIMENTO DE CARGOS PERMANENTES', 'EDITAL Nº. 03/2025')
    if declaration is None:
        declaration = ('A Presidente da Fundação Municipal Permanente, torna pública a abertura das inscrições.',)
    start = page(1, *prior, *heading, *declaration,
                 '1. DISPOSIÇÕES FINAIS', 'O cargo consta no Anexo I.')
    annex = ('ANEXOS', 'ANEXO I PROGRAMA DA SELEÇÃO') if publisher_heading else ('ANEXO I',)
    end = page(2, *annex, 'Analista de Registros Permanentes',
               f'30 cm -20 {publication_id} - 1' if with_marker else 'Final sem índice editorial',
               'Trecho de outra publicação')
    pdf = document(start, end)
    publisher = local.MINAS_API + 'ObterEdicaoPorDataPublicacao?dataPublicacao=' + DAY
    parent = local.MINAS + 'main-APP.js'
    envelope = canonical({'erros': [], 'dados': {'dataPublicacao': DAY, 'cadernos': [
        {'id': 3, 'descricao': 'Diário do Executivo'}], 'arquivoCadernoPrincipal': {
        'descricaoCaderno': 'Diário do Executivo', 'arquivo': b64encode(pdf).decode(), 'pagina': 1,
        'totalPaginas': 2, 'arquivoUnico': True}}})
    edition = {'id': 3, 'title': 'Diário do Executivo', 'date': DAY, 'url': local.MINAS_API + 'ObterEdicaoPorId/3',
               'listing_url': publisher, 'listing_parent': parent, 'pdf_url': publisher, 'pdf_parent': parent,
               'pdf_response_sha256': digest(envelope), 'pdf_encoding': 'mg-caderno-json-base64',
               'pdf_expected_pages': 2, 'pdf_page_offset': 0}
    payload = dict(source('mg-publication', 'mg-jornal', local.MINAS), editions=[edition],
                   requests=[receipt(publisher, parent, envelope)])
    return payload, {digest(envelope): envelope}, pdf


def bh_fixture(*, missing_dom=False, start=DAY, stop=DAY):
    exact = ARCHIVE + '?' + urlencode({MODE: CONTEST_MODE, MIN_DATE: start, MAX_DATE: stop})
    roster = ARCHIVE + '?' + urlencode({MODE: CONTEST_MODE})
    title = 'Prodabel - Edital Nº 03/2025'
    dated = index(CONTEST_MODE, start=start, end=stop, entries=((COMPANY, title),)).encode()
    entries = index(CONTEST_MODE, entries=((COMPANY, title),)).encode()
    body = detail(CONTEST_MODE, '21/03/2025', '', attachments=[
        attachment(title, '21/03/2025', act=None if missing_dom else LINK, file=FILE),
        attachment('Retificação Edital Nº 03/2025', '21/03/2025', file=HOME + 'sites/default/files/retificacao.pdf'),
    ]).encode()
    payload = dict(source('bh-executive', 'portal', HOME), day=start, window=[start, stop], archive_coverage=[{
        'id': 'pbh-executive-concurso', 'kind': 'pbh-recruitment', 'state': 'partial',
        'query': {'url': exact, 'sha256': digest(dated)}, 'roster': {'url': roster, 'sha256': digest(entries)},
        'pages': [{'url': COMPANY, 'publication_date': DAY, 'sha256': digest(body)}],
    }], requests=[receipt(exact, ARCHIVE, dated), receipt(roster, ARCHIVE, entries), receipt(COMPANY, roster, body)])
    return payload, {digest(raw): raw for raw in (dated, entries, body)}


def dom_fixture(pdf=None):
    pub = daily_bh_gazette.PUBLISHER
    script = pub + 'js/app.reviewed.js'
    listing = daily_bh_gazette.DAY.format(date=DAY)
    summary = daily_bh_gazette.API + '/edicoes/19/sumario'
    act = daily_bh_gazette.API + '/edicoes/atos/12345/publicado'
    issuer = {'id': 9, 'sigla_orgao': 'PRODABEL', 'nome_orgao': 'Empresa Municipal', 'poder': 'E'}
    title = HEADING + '\n\nCONCURSO PÚBLICO'
    html = (f'<html><body><p>{HEADING}</p><p>CONCURSO PÚBLICO</p>'
            '<p>A Empresa Municipal torna pública a realização do Concurso Público.</p>' +
            '<p>Cláusula de abertura</p>' * 6 + '<p>Assinatura do candidato.</p>'
            '<p>Nome completo do responsável.</p></body></html>')
    issue = bh_edition(19, DAY)
    if pdf is not None:
        issue['documento_jornal'].update(hash_arquivo=digest(pdf), size=str(len(pdf)))
    rows = [(pub, None, b'<script src="js/app.reviewed.js"></script>'),
            (script, pub, b'env.json /v1/edicoes/buscarpublicacaopordata /sumario /v1/documentos/ visualizacao/ato/'
                          b' /v1/edicoes/atos/ concat(x,"/publicado")'),
            (pub + 'env.json', script, canonical({'VUE_APP_URL_API': daily_bh_gazette.PROFILE['api_origin']})),
            (listing, script, canonical(bh_list(issue))),
            (summary, listing, canonical(bh_list({'tipo': 'A', 'id': 12345, 'descricao': title, 'orgao': issuer}))),
            (act, summary, canonical({'success': True, 'data': {'id': 12345, 'edicao_id': 19, 'orgao_id': 9,
                 'orgao': issuer, 'titulo_ato': title, 'conteudo_html': html}}))]
    return [receipt(*row) for row in rows], {digest(raw): raw for _, _, raw in rows}


def bh_print_fixture(*, listed_pdf=False):
    def page(number, *lines):
        return (str(number), 'SEXTA-FEIRA, 21 DE MARÇO DE 2025 DIÁRIO OFICIAL DO MUNICÍPIO', 'BELO HORIZONTE',
                'Poder Executivo', *lines, f'Dom3.indd   {number} 20/03/2025', 'Documento assinado digitalmente',
                'Hash da assinatura: 0123456789ABCDEFFEDCBA98.')

    start = page(1, HEADING, 'CONCURSO PÚBLICO', 'A Empresa Municipal torna pública a realização do Concurso Público.',
                 '1. DISPOSIÇÕES FINAIS', 'As vagas estão no Anexo I.')
    end = page(2, 'ANEXO I', 'Analista de Registros Permanentes', 'Assinatura do candidato.',
               'Nome completo do responsável.', 'Trecho de outra publicação')
    raw = document(start, end)
    host = daily_bh_gazette.PUBLISHER
    url = daily_bh_gazette.API + '/documentos/document-19?prefix=20250320'
    listing = daily_bh_gazette.API + '/edicoes/19/sumario'
    payload = dict(source('bh-publication', 'dom', host), publications=[{'kind': 'act', 'date': DAY,
        'title': HEADING + '\n\nCONCURSO PÚBLICO', 'edition_id': 19, 'url': LINK,
        'issuer': 'Empresa Municipal', 'listing_url': listing, 'publication_id': '12345'}],
        editions=[{'id': 19, 'date': DAY, 'pdf_url': url, 'pdf_encoding': 'pdf',
                   'pdf_size': len(raw), 'pdf_sha256': digest(raw)}])
    incoming, blobs = dom_fixture(raw)
    bodies = {row['url']: blobs[row['sha256']] for row in incoming}
    if listed_pdf:
        payload['requests'] = [receipt(url, daily_bh_gazette.DAY.format(date=DAY), raw)]
    else:
        bodies[url] = raw

    def factory(root, profile, directory, deadline):
        def network(endpoint, method, body, headers, limit, deadline, **options):
            return Response(endpoint, bodies[endpoint], 200, {'content-type': 'application/pdf' if endpoint == url else ''})
        return OfficialFetch(root, profile, directory, deadline, network=network)

    return payload, factory, {digest(raw): raw}


class LocalOpeningTest(unittest.TestCase):
    def test_mg_replays_native_bounds_and_withholds_next_act_on_same_physical_page(self):
        payload, retained, pdf = mg_fixture()
        candidate, = local.discover(payload, retained)
        captured, bodies = local.capture(payload, retained, candidate)
        manifest = captured['manifest']
        self.assertEqual(bodies[manifest['pdf_sha256']], pdf)
        self.assertEqual((manifest['publication_id'], manifest['page_start'], manifest['page_end']), ('4634021', 1, 2))
        self.assertEqual(captured, local.replay(manifest, bodies))
        self.assertEqual(local.literal_proof(captured, 'Analista de Registros Permanentes', page=2)['page'], 2)
        with self.assertRaises(ValueError):
            local.literal_proof(captured, 'Trecho de outra publicação', page=2)
        altered = deepcopy(manifest)
        altered['ranges'][1]['end'] += 1
        with self.assertRaises(ValueError):
            local.replay(altered, bodies)

    def test_mg_without_press_marker_does_not_invent_terminal_boundary(self):
        payload, retained, _ = mg_fixture(with_marker=False)
        self.assertEqual(local.discover(payload, retained), [])

    def test_mg_second_act_starts_only_after_an_actual_printer_boundary(self):
        prior = ('Outro assunto: compra de equipamentos.', '3 cm -19 9147213 - 1')
        payload, retained, _ = mg_fixture(publisher_heading=True, prior=prior)
        candidate, = local.discover(payload, retained)
        result, bodies = local.capture(payload, retained, candidate)
        self.assertNotIn('compra de equipamentos', result['article_text'])
        self.assertEqual(local.replay(result['manifest'], bodies), result)
        payload, retained, _ = mg_fixture(publisher_heading=True, prior=prior[:1])
        self.assertEqual(local.discover(payload, retained), [])

    def test_titled_annexes_require_ordered_content_after_final_provisions(self):
        early = 'ANEXO I - Vagas;\nANEXO II - Requisitos;\n15. DAS DISPOSIÇÕES FINAIS\n'
        first = 'ANEXO 1 QUADRO DE VAGAS\nAnalista regional com lotação na capital.\n'
        second = 'ANEXO 2 REQUISITOS\nDiploma em sistemas de informação ou redes.\n'
        self.assertTrue(local._complete_annexes(early + first + second, inline=True))
        self.assertFalse(local._complete_annexes('Integram este edital os Anexos I e II.\n' +
                                                 early.splitlines()[-1] + '\n' + first, inline=True))
        for broken in (early, early + first, early + first + 'ANEXO 2 REQUISITOS',
                       early + first + first + second):
            self.assertFalse(local._complete_annexes(broken, inline=True))

    def test_mg_printed_publisher_heading_certifies_same_article_scope(self):
        payload, retained, pdf = mg_fixture(publisher_heading=True)
        candidate, = local.discover(payload, retained)
        self.assertEqual((candidate['agency'], candidate['title'], candidate['notice_year']),
                         ('Fundação Municipal Permanente - FMP', 'EDITAL SGP/FMP Nº 03/2025', '2025'))
        result, artifacts = local.capture(payload, retained, candidate)
        self.assertEqual(local.replay(result['manifest'], artifacts), result)
        misleading = ('Fundação Outra - FO\nEDITAL SGP/FMP Nº 03/2025\n'
                      'Concurso Público para provimento de cargos permanentes\n'
                      'A Presidente da Fundação Municipal Permanente, torna pública a abertura das inscrições.')
        self.assertIsNone(local._mg_opening(misleading))

    def test_bh_requires_same_dated_opening_row_with_both_official_links(self):
        payload, bodies = bh_fixture()
        candidate, = local.discover(payload, bodies)
        self.assertEqual((candidate['publication_id'], candidate['source_url'], candidate['gazette_url']),
                         ('12345', FILE, LINK))
        payload, bodies = bh_fixture(missing_dom=True)
        self.assertEqual(local.discover(payload, bodies), [])

    def test_bh_preserves_exact_act_date_inside_overlap(self):
        payload, bodies = bh_fixture(start='2025-03-20')
        candidate, = local.discover(payload, bodies)
        self.assertEqual(candidate['date'], DAY)
        self.assertNotEqual(candidate['date'], payload['day'])

    def test_bh_daily_dom_owns_only_exact_opening_pages_without_pbhs_attachment(self):
        payload, fetcher, _ = bh_print_fixture()
        candidate, = local.discover(payload, {})
        result, retained = local.capture(payload, {}, candidate, gazette_fetcher=fetcher)
        manifest = result['manifest']
        self.assertEqual((manifest['page_start'], manifest['page_end']), (1, 2))
        self.assertEqual(result, local.replay(manifest, retained))
        self.assertEqual(local.literal_proof(result, 'Analista de Registros Permanentes', page=2)['page'], 2)
        with self.assertRaises(ValueError):
            local.literal_proof(result, 'Trecho de outra publicação', page=2)
        changed = deepcopy(manifest)
        changed['edition_pdf_sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            local.replay(changed, retained)
        changed = deepcopy(manifest)
        changed['receipt']['bytes'] -= 1
        with self.assertRaises(ValueError):
            local.replay(changed, retained)

    def test_bh_daily_reuses_exact_retained_print_issue(self):
        payload, fetcher, checkpoint_bodies = bh_print_fixture(listed_pdf=True)
        candidate, = local.discover(payload, checkpoint_bodies)
        result, retained = local.capture(payload, checkpoint_bodies, candidate, gazette_fetcher=fetcher)
        self.assertEqual(result['manifest']['receipt'], payload['requests'][0])
        self.assertEqual(result, local.replay(result['manifest'], retained))

    def test_bh_replays_retained_native_dom_publication_and_rejects_wrong_issuer(self):
        candidate = {'publication_id': '12345', 'date': DAY, 'gazette_url': LINK, 'issuer_route': 'prodabel'}
        rows, retained = dom_fixture()
        proof = daily_bh_gazette.replay(rows, retained, candidate, HEADING, AGENCY)
        self.assertIn('torna publica a realizacao do concurso publico', proof)
        with self.assertRaises(ValueError):
            daily_bh_gazette.replay(rows, retained, dict(candidate, issuer_route='saude'), HEADING, AGENCY)
        broken = dict(retained, **{rows[-1]['sha256']: b'Tampered source bytes'})
        with self.assertRaises(ValueError):
            daily_bh_gazette.replay(rows, broken, candidate, HEADING, AGENCY)
