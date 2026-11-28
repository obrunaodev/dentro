"""Exercise bounded TRF5 form navigation and typed evidence decisions."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from urllib.parse import parse_qs

from rebuild.core.encoding import digest
from rebuild.listings.range_http import OfficialFetch
from rebuild.listings.publisher_rules import TRF5_DIARY, TRF5_DIARY_FORM
from rebuild.transport.http import Response, SourceFailure
from rebuild.listings.range_trf5_acts import evidence, find_acts, identity
from rebuild.listings.range_trf5_calendar import CALENDAR, legal_day, read_calendar
from rebuild.listings.range_trf5_form import DiarySession, FORM_PATH, HOME, MONTHS, PROFILE, verify_navigation


VIEWSTATE = 'ExampleFixtureStateABC123'
COOKIE = 'FromFixtureOnly123'
SERIAL = '2.0/2026'
DAY = date(2026, 11, 19)
ACT_PAGE = """
ATO Nº 811/2026
O presidente do Tribunal Regional Federal da 5ª Região, junto ao Instituto Brasileiro de Formação
e Capacitação - IBFC, no Edital de Abertura de Inscrições do Concurso Público publicado no Diário
Oficial da União de 20/05/2024, Seção 3, resolve homologar o pedido de desistência de nomeação.
Resultado Final, homologado pelo Ato nº 512, de 12/10/2024, publicado no Diário Oficial da União
de 14/10/2024, Seção 1. Documento assinado eletronicamente por Nome Sintético, em 18/11/2026, às 15:20.
"""
DIRECT_PAGE = """
EDITAL DE CONCURSO PÚBLICO PARA SERVIDORES Nº 77/2026
O Tribunal Regional Federal da 5ª Região convoca para procedimento de heteroidentificação ante a situação sub judice.
Aplicam-se os itens do EDITAL nº 9, DE 15 DE MAIO DE 2024 - RETIFICADO.
Documento assinado eletronicamente por Nome Sintético, em 19/11/2026, às 11:25.
"""
BOUNDARY_PAGE = """
DECISÃO
PA Nº 0000001-01.2026.4.05.7777
Nomeio uma candidata, em virtude de habilitação em Concurso Público. Edital de Remoção Interna nº 66/2026.
Documento assinado eletronicamente por Nome Sintético, em 19/11/2026, às 19:15.
"""


def _fields(form):
    fields = {form: form, 'autoScroll': '', form + ':_link_hidden_': '',
              form + ':j_idcl': '', form + ':_idcl': '', 'javax.faces.ViewState': VIEWSTATE}
    return ''.join(f'<input type="hidden" name="{name}" value="{value}">' for name, value in fields.items())


def _option(field, value, label, *, selected=False, event=''):
    flag = ' selected="selected"' if selected else ''
    return (f'<select id="{field}" name="{field}"{event}>'
            f'<option value="{value}"{flag}>{label}</option></select>')


def _filters(*, selected=False):
    return ''.join([
        _option('frmVisao:orgao', '5', 'TRIBUNAL REGIONAL FEDERAL DA 5ª REGIÃO', selected=selected),
        _option('frmVisao:edicao', '2', 'Administrativo', selected=selected),
        _option('frmVisao:periodo', '2026', '2026', selected=selected, event=' onchange="atuMeses();"'),
        _option('frmVisao:meses', '11' if selected else '', 'Novembro' if selected else 'Selecione', selected=selected),
    ])


def _search(*, landing=False):
    state = f';jsessionid={COOKIE}' if landing else ''
    script = (
        "atuMeses=function(){A4J.AJAX.Submit('frmVisao',null,{'similarityGroupingId':'frmVisao:j_id42',"
        "'parameters':{'frmVisao:j_id42':'frmVisao:j_id42'},'actionUrl':'" + FORM_PATH + state + "'} )};"
    )
    return (f'<form id="frmVisao" name="frmVisao" method="post" action="{FORM_PATH}{state}">'
            f'<script>{script}</script>{_filters(selected=not landing)}'
            '<input id="frmVisao:j_id48" name="frmVisao:j_id48" type="submit" value="Pesquisar">'
            f'{_fields("frmVisao")}</form>')


def _rows(number, *, wrong_row=False):
    headings = ''.join(f'<th>{label}</th>' for label in
                       ('Descrição', 'Edição', 'Data de Disponibilização', 'Arquivo', 'Prorrogação'))
    items = []
    for index in range(number):
        title = f'Diário Eletrônico Administrativo TRF5 {2 - index}.0/2026'
        control = f'frmPesquisa:tDiarios:{index + int(wrong_row)}:j_id67'
        items.append(f'<tr class="rich-table-row"><td>{title}</td><td>Administrativo</td><td>{19-index}/11/2026</td>'
                     f'<td><a href="#" target="_blank" title="Arquivo" '
                     f'onclick="return oamSubmitForm(\'frmPesquisa\',\'{control}\',\'_blank\',[]);">'
                     f'<img alt="{title}"></a></td><td></td></tr>')
    return f'<table id="frmPesquisa:tDiarios"><tr>{headings}</tr>{"".join(items)}</table>'


def _list():
    action = ("A4J.AJAX.Submit('frmPesquisa',event,{'similarityGroupingId':'frmPesquisa:j_id94',"
              "'parameters':{'frmPesquisa:j_id94':'frmPesquisa:j_id94'} } )")
    field = 'frmPesquisa:quantidadeRegistros'
    options = ''.join(f'<option value="{value}">{value}</option>' for value in (10, 25, 50, 100))
    return (f'{_search()}<form id="frmPesquisa" name="frmPesquisa" method="post" action="{FORM_PATH}">'
            f'{_rows(1)}<table><tr><td>Total de itens: 2</td></tr></table>'
            f'<input id="frmPesquisa:pagina" name="frmPesquisa:pagina" value="1">'
            f'<select id="{field}" name="{field}" onchange="{action}">{options}</select>'
            f'{_fields("frmPesquisa")}</form>')


class TransportTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.posts = []
        self.wrong_row = False
        self.override_landing = None
        self.fetch = OfficialFetch(PROFILE, {'hosts': ['www.cnj.jus.br', 'www.trf5.jus.br', 'www4.trf5.jus.br']},
                                   self.directory, time.monotonic() + 10, network=self.network)
        self.fetch.seen.add(HOME)

    def network(self, url, method, body, headers, limit, deadline, **options):
        media = {'content-type': 'text/html; charset=utf-8'}
        if url == TRF5_DIARY:
            self.assertEqual((method, body, headers), ('GET', None, {}))
            raw = (self.override_landing or _search(landing=True)).encode()
            return Response(url, raw, 200, {**media, 'set-cookie': f'JSESSIONID={COOKIE}; Path=/diarioeletinternet'})
        self.assertEqual((url, method, headers['cookie']), (TRF5_DIARY_FORM, 'POST', f'JSESSIONID={COOKIE}'))
        params = {key: value[0] for key, value in parse_qs(body.decode(), keep_blank_values=True).items()}
        self.assertEqual(params['javax.faces.ViewState'], VIEWSTATE)
        self.posts.append(params)
        if 'frmVisao:j_id42' in params:
            raw = _option('frmVisao:meses', '11', 'Novembro')
        elif 'frmVisao:j_id48' in params:
            raw = _list()
        elif 'frmPesquisa:j_id94' in params:
            raw = f'<html>{_rows(2, wrong_row=self.wrong_row)}{_fields("frmPesquisa")}</html>'
        elif params['frmPesquisa:_idcl']:
            return Response(url, b'%PDF-1.7 fixture %%EOF', 200, {'content-type': 'application/pdf'})
        else:
            self.fail('Unrecognized publisher form phase')
        return Response(url, raw.encode(), 200, media)

    def test_exact_month_scope_row_and_private_state(self):
        duplicate = f'<a href="{TRF5_DIARY}">Diário Eletrônico da JF 5ª Região</a>' * 2
        verify_navigation(Response(HOME, duplicate.encode(), 200, {}))
        session = DiarySession(self.fetch)
        *_, rows = session.month(2026, 11)
        self.assertEqual([(day, serial) for day, serial, _ in rows], [(DAY, SERIAL), (date(2026, 11, 18), '1.0/2026')])
        with self.assertRaisesRegex(SourceFailure, 'unknown_edition_control'):
            session.edition(DAY, SERIAL, 'frmPesquisa:tDiarios:1:j_id67')
        pdf = session.edition(*rows[0])
        self.assertEqual([post.get('frmVisao:meses') for post in self.posts[:2]], ['', '11'])
        self.assertEqual(self.posts[2]['frmPesquisa:quantidadeRegistros'], '25')
        self.assertEqual(self.fetch.receipts[-1]['sha256'], digest(pdf.raw))
        self.assertEqual(self.fetch.receipts[-1]['trf5_control'], rows[0][2])
        receipts = repr(self.fetch.receipts).encode()
        retained = b''.join(path.read_bytes() for path in self.directory.iterdir())
        for value in (VIEWSTATE, COOKIE):
            self.assertNotIn(value.encode(), receipts)
            self.assertNotIn(value.encode(), retained)
        self.assertEqual(self.fetch.cache, {})

    def test_rejects_generic_post_and_unverified_publisher_action(self):
        with self.assertRaisesRegex(SourceFailure, 'unverified_token_request'):
            self.fetch(TRF5_DIARY_FORM, method='POST', body=b'bad', parent=HOME)
        self.override_landing = _search(landing=True).replace(FORM_PATH, '//elsewhere.example/form')
        with self.assertRaisesRegex(SourceFailure, 'form_action_unverified'):
            DiarySession(self.fetch).month(2026, 11)
        self.assertEqual(self.posts, [])

    def test_rejects_wrong_retained_row_action(self):
        self.wrong_row = True
        with self.assertRaisesRegex(SourceFailure, 'edition_row_unverified'):
            DiarySession(self.fetch).month(2026, 11)
        self.assertEqual(len(self.posts), 3)

    def test_rejects_session_echo_outside_reviewed_markup(self):
        self.override_landing = _search(landing=True) + f'<p>{VIEWSTATE}</p>'
        with self.assertRaisesRegex(SourceFailure, 'session_echo_unverified'):
            DiarySession(self.fetch).month(2026, 11)
        self.assertEqual(list(self.directory.iterdir()), [])


class CoverageTest(unittest.TestCase):
    def test_closure_shifts_legal_day_without_changing_availability(self):
        months = ''.join(f'<tr><th scope="row">{month}</th><td>{20 if index == 11 else 1:02}.{index:02}.2026 '
                         '(feriado) — Teste</td></tr>' for index, month in enumerate(MONTHS, 1))
        html = ('<h1 class="site-title">Feriados e Pontos Facultativos — Ano de 2026</h1>'
                '<section aria-labelledby="titulo-feriados"><table class="data-table">'
                '<tr><th scope="col">Mês</th><th scope="col">Feriados</th></tr>' + months +
                '</table></section><section aria-labelledby="titulo-pontos"><table class="data-table">'
                '<tr><th scope="col">Mês</th><th scope="col">Pontos facultativos</th></tr></table></section>')
        calendar = read_calendar(Response(CALENDAR, html.encode(), 200, {}))
        self.assertEqual(legal_day(DAY, calendar), date(2026, 11, 23))
        self.assertEqual(legal_day(date(2026, 11, 13), calendar), date(2026, 11, 16))
        self.assertIsNone(legal_day(date(2026, 12, 31), calendar))

    def test_classifies_scoped_acts_and_leaves_appointment_unresolved(self):
        bridged, direct, unresolved = find_acts([ACT_PAGE, DIRECT_PAGE, BOUNDARY_PAGE], DAY)
        self.assertEqual(bridged['homologation_number'], '512')
        self.assertEqual(bridged['opening_published'], '2024-05-20')
        self.assertEqual((direct['opening_number'], direct['opening_signed'], direct['page']), ('9', '2024-05-15', 2))
        self.assertEqual(unresolved['reason'], 'unresolved_exact_opening_reference')
        self.assertNotIn('opening_number', unresolved)
        self.assertEqual(find_acts([ACT_PAGE.replace(' - IBFC', '')], DAY)[0]['reason'],
                         'unresolved_exact_opening_reference')
        self.assertEqual(find_acts(['EDITAL Nº 91/2026\nPromoção de juízes em exercício.'], DAY), [])

    def test_typed_progress_carries_exact_opening_and_no_lifecycle(self):
        lead, = find_acts([DIRECT_PAGE], DAY)
        opening = identity('edital', 'EDITAL Nº 9, DE 15 DE MAIO DE 2024', date(2024, 5, 15))
        edition = {'edition': SERIAL, 'id': 'b' * 64, 'available_on': DAY.isoformat(),
                   'published_on': '2026-11-23', 'pdf_sha256': 'a' * 64}
        item, proof = evidence(lead, edition, opening, {'direct': True}, {'month': '2026-11'})
        self.assertEqual(item['references'], [opening])
        self.assertIsNone(item['lifecycle'])
        self.assertEqual(item['published_on'], '2026-11-23')
        self.assertEqual(item['source']['proof_id'], proof['proof_id'])
        self.assertEqual(proof['available_on'], DAY.isoformat())


class ReplayTest(unittest.TestCase):
    def test_citation_replays_the_recorded_fallback_even_after_primary_succeeds(self):
        from rebuild.transport.bodies import retain
        from rebuild.listings.range_trf5_diary import _Retained

        primary = 'https://www.in.gov.br/leiturajornal?data=20-05-2024&secao=do3'
        alternate = primary.replace('/leiturajornal', '/web/guest/leiturajornal')
        pdf = 'https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer'
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            raw = {'old': b'captured fallback', 'new': b'later primary', 'page': b'certified copy'}
            keys = {key: retain(directory, body) for key, body in raw.items()}
            requests = [{'url': url, 'parent': parent, 'status': 200, 'method': 'GET',
                         'sha256': keys[key], 'bytes': len(raw[key])}
                        for key, url, parent in [('old', alternate, HOME), ('new', primary, HOME),
                                                 ('page', pdf, alternate)]]
            replay = _Retained({'requests': requests}, directory)
            replay.bind_citations({'opening': {'listing': {'url': alternate, 'sha256': keys['old']},
                                               'pdf_url': pdf, 'pdf_sha256': keys['page']}})
            with self.assertRaisesRegex(SourceFailure, 'retained_request_unverified'):
                replay(primary, parent=HOME)
            self.assertEqual(replay(alternate, parent=HOME).raw, raw['old'])
            self.assertEqual(replay(pdf, parent=alternate).raw, raw['page'])
            with self.assertRaisesRegex(SourceFailure, 'retained_request_unverified'):
                replay(pdf, parent=primary)

    def test_multi_month_replay_pins_the_landing_body_digest(self):
        from rebuild.transport.bodies import retain
        from rebuild.listings.range_trf5_diary import _Retained

        with TemporaryDirectory() as folder:
            directory = Path(folder)
            landings = [b'<html>month one</html>', b'<html>month two</html>']
            requests = [{'url': TRF5_DIARY, 'parent': HOME, 'status': 200, 'method': 'GET', 'bytes': len(raw),
                         'sha256': retain(directory, raw), 'trf5_phase': 'landing', 'trf5_selector': None,
                         'trf5_control': None} for raw in landings]
            replay = _Retained({'requests': requests}, directory)
            self.assertEqual(replay.form('landing', None, digest(landings[0])).raw, landings[0])
            self.assertEqual(replay.form('landing', None, digest(landings[1])).raw, landings[1])


class CitationTransportTest(unittest.TestCase):
    def test_section_retains_bounded_retry_signal_after_both_routes_fail(self):
        from rebuild.listings.range_members import TRANSIENT
        from rebuild.listings.range_trf5_citations import DOU_READERS, _section

        visits = []

        def network(url, *, parent, limit, timeout):
            visits.append((url, parent, timeout))
            raise SourceFailure('transport_TimeoutError')

        with self.assertRaises(SourceFailure) as error:
            _section(network, date(2024, 5, 20), 'DO3')
        self.assertIn(str(error.exception), TRANSIENT)
        self.assertEqual(visits, [(base + '?data=20-05-2024&secao=do3', HOME, 12) for base in DOU_READERS])
