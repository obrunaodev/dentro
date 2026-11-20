from datetime import date
import unittest
from urllib.parse import parse_qs, urlsplit

from rebuild.listings.range_http import Response
from rebuild.listings.range_member_pbh import scan_pbh_member_recruitment
from rebuild.listings.range_pbh_recruitment import ARCHIVE, HOME, MODALITIES, NAVIGATION, _blank_medical_form, scan_pbh_recruitment


WINDOW = date(2026, 11, 2), date(2026, 11, 8)
PROFILE = {'hosts': ['prefeitura.pbh.gov.br']}
CONTEST = HOME + 'saude/oportunidades-de-trabalho/concurso-publico-01-2025'
COMPANY = HOME + 'prodabel/oportunidades-de-trabalho/concurso-publico-01-2024'
SELECTION = HOME + 'saude/oportunidades-de-trabalho/selecao-publica-02-2020'
TEMPORARY = HOME + 'hospital-metropolitano-odilon-behrens/oportunidades-de-trabalho/processo-seletivo-simplificado-67'
CONTEST_MODE, SELECTION_MODE = MODALITIES
LINK = 'https://dom-web.pbh.gov.br/visualizacao/ato/12345'
FILE = HOME + 'sites/default/files/editais/edital.pdf'


def index(mode='All', *, start='', end='', entries=(), count=None, departments=(('All', 'Todos'),), issuer='All'):
    options = ''.join(f'<option value="{value}" {"selected" if mode == value else ""}>{value}</option>'
                      for value in ('All', *MODALITIES, 'Processo Seletivo Simplificado'))
    department_options = ''.join(f'<option value="{value}" {"selected" if issuer == value else ""}>{label}</option>'
                                 for value, label in departments)
    contents = ''.join(f'<a href="{url}">{title} - {mode}</a>' for url, title in entries)
    if contents:
        contents = (f'<div class="view-content">{contents}</div><div class="view-footer">'
                    f'Nº de Publicações: {len(entries) if count is None else count}</div>')
    else:
        contents = '<div class="view-empty">Não há resultado para a pesquisa.</div>'
    return f'''<div class="view-id-programas_e_projetos view-display-id-page_8">
      <form class="views-exposed-form" action="/oportunidades-de-trabalho" method="get">
        <select name="filtro_orgao">{department_options}</select>
        <select name="field_situacao_processo_seletivo_value"><option value="All" selected>Todos</option></select>
        <select name="field_modalidade_value">{options}</select>
        <input type="date" name="field_data_de_publicacao_value[min]" value="{start}">
        <input type="date" name="field_data_de_publicacao_value[max]" value="{end}">
      </form>{contents}</div>'''


def attachment(title, stamp, *, act=LINK, file=None):
    act_link = f'<a href="{act}" target="_blank">Ato</a>' if act else ''
    file_link = f'<a href="{file}" target="_blank">PDF</a>' if file else ''
    return (f'<tr><td>{title}</td><td><a href="/taxonomy/term/4597">Ícone</a>{act_link}</td>'
            f'<td>{file_link}</td><td>{stamp}</td></tr>')


def detail(mode, published, row_date, *, repeat=1, attachments=None):
    contents = attachment('Nomeação', row_date) * repeat if attachments is None else ''.join(attachments)
    return f'''<div>
      <p>criado em 04/11/2026 - atualizado em 05/11/2026</p>
      <span class="lbl-licitacao">DATA DA PUBLICAÇÃO: {published}</span>
      <span class="lbl-licitacao">MODALIDADE: {mode}</span>
      <div class="views-field-field-historico-da-licitacao"><table data-striping="1">
        <tr><th>Título</th><th>Link</th><th>Arquivo</th><th>Data</th></tr>
        {contents}
      </table></div></div>'''


class TestPBHRecruitment(unittest.TestCase):
    def test_requires_a_blank_applicant_form_not_just_its_caption(self):
        head = ('Declaração para Exame Médico Admissional. O candidato deverá rubricar todas as folhas e assinar. '
                'NOME: ________ CPF: _______ ENDEREÇO: _____')
        tail = 'Encerra-se o preenchimento desta declaração. Data ASSINATURA DO(A) CANDIDATO(A)'
        self.assertTrue(_blank_medical_form([head, tail]))
        self.assertFalse(_blank_medical_form([head.replace('___', ''), tail]))
        self.assertFalse(_blank_medical_form([head]))

    def test_member_scope_requires_publisher_department_and_owner_detail(self):
        home = HOME + 'saude'
        departments = (('All', 'Todos'), ('851', 'Saúde'), ('846', 'Prodabel'))
        linked = Response(home, f'<a href="{ARCHIVE}">Oportunidades de Trabalho</a>'.encode(), 200, {})
        attempts = []

        def fetch(url, *, parent):
            attempts.append((url, parent))
            if url == ARCHIVE:
                raw = index(departments=departments)
            elif url == CONTEST:
                raw = detail(CONTEST_MODE, '04/11/2026', '05/11/2026')
            else:
                values = parse_qs(urlsplit(url).query)
                self.assertEqual(values['filtro_orgao'], ['851'])
                mode, = values['field_modalidade_value']
                entries = ((CONTEST, 'Saúde'), (COMPANY, 'Prodabel')) if mode == CONTEST_MODE else ()
                raw = index(mode, start='2026-11-02', end='2026-11-08',
                            entries=entries, departments=departments, issuer='851')
            return Response(url, raw.encode(), 200, {})

        result = {'archive_coverage': [], 'gaps': [], 'publications': []}
        scan_pbh_member_recruitment(linked, home, 'Secretaria Municipal de Saúde', WINDOW, fetch, result)
        index_result, = result['archive_coverage']
        self.assertEqual(index_result['department_value'], '851')
        self.assertEqual(index_result['status'], 'partial')
        self.assertEqual([item['url'] for item in result['publications']], [CONTEST])
        self.assertEqual(result['publications'][0]['date'], '2026-11-04')
        self.assertEqual([gap['reason'] for gap in result['gaps']], ['pbh_member_recruitment_listing_outside_member'])
        self.assertNotIn(COMPANY, [url for url, _ in attempts])

    def test_member_scope_refuses_missing_or_ambiguous_department_name(self):
        home = HOME + 'units'
        linked = Response(home, f'<a href="{ARCHIVE}">Oportunidades de Trabalho</a>'.encode(), 200, {})
        for departments in ((('All', 'Todos'), ('79', 'Saúde')),
                            (('All', 'Todos'), ('79', 'Units'), ('70', 'Unidade'))):
            def fetch(url, *, parent):
                self.assertEqual((url, parent), (ARCHIVE, home))
                return Response(url, index(departments=departments).encode(), 200, {})

            result = {'archive_coverage': [], 'gaps': [], 'publications': []}
            scan_pbh_member_recruitment(linked, home, 'Unidade', WINDOW, fetch, result)
            self.assertEqual(result['archive_coverage'], [])
            self.assertEqual([gap['reason'] for gap in result['gaps']], ['pbh_member_recruitment_department_unqualified'])

    def test_registry_channel_follows_city_navigation_and_rejects_changed_filter(self):
        home = HOME + 'saude'
        member = Response(home, b'<a href="/">Portal</a>', 200, {})
        form = index(departments=(('All', 'Todos'), ('970', 'Saúde')))
        pages = {HOME: f'<a href="{ARCHIVE}">Oportunidades</a>', ARCHIVE: form}
        calls = []

        def fetch(url, *, parent):
            calls.append((url, parent))
            if url in pages:
                raw = pages[url]
            else:
                values = parse_qs(urlsplit(url).query)
                self.assertEqual(values['filtro_orgao'], ['970'])
                raw = index(values['field_modalidade_value'][0], start='2026-11-02', end='2026-11-08',
                            departments=(('All', 'Todos'), ('970', 'Saúde')), issuer='970')
            return Response(url, raw.encode(), 200, {})

        result = {'archive_coverage': [], 'gaps': [], 'publications': []}
        scan_pbh_member_recruitment(member, home, 'Saúde', WINDOW, fetch, result,
                                    channel={'value': '851', 'label': 'Saúde'})
        self.assertEqual(calls, [(HOME, home), (ARCHIVE, HOME)])
        self.assertEqual(result['archive_coverage'], [])
        self.assertEqual(result['gaps'][0]['reason'], 'pbh_member_recruitment_registry_mapping_changed')
        result = {'archive_coverage': [], 'gaps': [], 'publications': []}
        scan_pbh_member_recruitment(member, home, 'Saúde', WINDOW, fetch, result,
                                    channel={'value': '970', 'label': 'Saúde'})
        coverage, = result['archive_coverage']
        self.assertEqual(coverage['status'], 'checked')
        self.assertEqual([item['rows'] for item in coverage['queries']], [0, 0])
        self.assertEqual(result['gaps'], [])

    def setUp(self):
        self.bodies = {node: f'<a href="{child}">Navegação</a>'
                       for node, child in zip((HOME, *NAVIGATION), NAVIGATION)}
        self.bodies[HOME] += f'<a href="{ARCHIVE}">Oportunidades de Trabalho</a>'
        self.bodies.update({ARCHIVE: index(), CONTEST: detail(CONTEST_MODE, '29/03/2025', '04/11/2026'),
                            COMPANY: detail(CONTEST_MODE, '01/03/2024', '01/11/2026'),
                            SELECTION: detail(SELECTION_MODE, '03/11/2026', '01/11/2026'),
                            TEMPORARY: detail('Processo Seletivo Simplificado', '03/11/2026', '03/11/2026')})
        self.inventory = ((CONTEST, 'Saúde'), (COMPANY, 'Prodabel'))
        self.queried = []

    def fetch(self, url, *, parent=None):
        self.queried.append((url, parent))
        if not url.startswith(ARCHIVE + '?'):
            body = self.bodies[url]
        else:
            self.assertEqual(parent, ARCHIVE)
            filters = parse_qs(urlsplit(url).query)
            mode, = filters['field_modalidade_value']
            entries = {CONTEST_MODE: self.inventory, SELECTION_MODE: ((SELECTION, 'Saúde'),),
                       'Processo Seletivo Simplificado': ((TEMPORARY, 'Hospital Odilon Behrens'),)}[mode]
            if len(filters) == 1:
                body = index(mode, entries=entries, count=self.roster_count if mode == CONTEST_MODE else None)
            else:
                body = index(mode, start=self.echo_start, end='2026-11-08',
                             entries=self.dated_contests if mode == CONTEST_MODE else entries)
        return Response(url, body.encode(), 200, {})

    roster_count = None
    echo_start = '2026-11-02'
    dated_contests = ()

    def test_separates_dates_and_reads_listed_company_without_enrolling_temporary_mode(self):
        result = scan_pbh_recruitment(HOME, WINDOW, self.fetch, PROFILE)
        self.assertEqual(result['editions'], [])
        self.assertEqual([gap['reason'] for gap in result['gaps']],
                         ['pbh_recruitment_retention_and_other_channels_unverified'])
        self.assertEqual([(p['date_origin'], p['date'], p['url']) for p in result['publications']],
                         [('pbh_attachment_table', '2026-11-04', CONTEST),
                          ('pbh_edital_publication_date', '2026-11-03', SELECTION)])
        self.assertEqual(result['publications'][0]['attachment_urls'], [LINK])
        self.assertEqual(result['archive_coverage'][0]['query']['result_count'], 0)
        self.assertEqual(result['archive_coverage'][0]['listed_company_urls'], [COMPANY])
        self.assertEqual([c['state'] for c in result['archive_coverage']], ['observed', 'observed'])
        self.assertTrue(any(url == COMPANY for url, _ in self.queried))
        self.assertFalse(any(url == TEMPORARY or 'Simplificado' in url for url, _ in self.queried))

    def test_discovers_company_edital_and_deduplicates_identical_attachment_rows(self):
        self.dated_contests = ((COMPANY, 'Prodabel'),)
        self.bodies[COMPANY] = detail(CONTEST_MODE, '03/11/2026', '04/11/2026', repeat=2)
        result = scan_pbh_recruitment(HOME, WINDOW, self.fetch, PROFILE)
        company = [p for p in result['publications'] if p['url'] == COMPANY]
        self.assertEqual([(p['date_origin'], p['date'], p['issuer_route']) for p in company],
                         [('pbh_attachment_table', '2026-11-04', 'prodabel'),
                          ('pbh_edital_publication_date', '2026-11-03', 'prodabel')])
        self.assertEqual(result['archive_coverage'][0]['pages'][0]['attachment_rows'], 2)

    def test_preserves_confirmed_opening_with_unrecognized_attachment_inventory(self):
        self.bodies[SELECTION] = self.bodies[SELECTION].replace('<th>Data</th>', '<th>Alterado</th>')
        result = scan_pbh_recruitment(HOME, WINDOW, self.fetch, PROFILE)
        self.assertEqual([p['date_origin'] for p in result['publications'] if p['url'] == SELECTION],
                         ['pbh_edital_publication_date'])
        self.assertEqual(result['archive_coverage'][1]['state'], 'partial')
        self.assertEqual(result['gaps'][-1], {'url': SELECTION, 'scope': 'attachments',
                                             'reason': 'pbh_recruitment_attachment_columns_unrecognized'})

    def test_empty_response_without_date_echo_remains_blocked(self):
        self.echo_start = '2026-11-01'
        result = scan_pbh_recruitment(HOME, WINDOW, self.fetch, PROFILE)
        self.assertEqual([c['state'] for c in result['archive_coverage']], ['blocked', 'blocked'])
        self.assertEqual([g['reason'] for g in result['gaps'][1:]], ['pbh_recruitment_filter_unacknowledged'] * 2)

    def test_index_total_detects_missing_roster_page(self):
        self.roster_count = 3
        result = scan_pbh_recruitment(HOME, WINDOW, self.fetch, PROFILE)
        self.assertEqual(result['archive_coverage'][0]['state'], 'blocked')
        self.assertEqual(result['gaps'][1]['reason'], 'pbh_recruitment_index_incomplete')

    def test_detail_change_date_cannot_substitute_for_missing_attachment_date(self):
        self.bodies[CONTEST] = detail(CONTEST_MODE, '29/03/2025', '')
        result = scan_pbh_recruitment(HOME, WINDOW, self.fetch, PROFILE)
        self.assertEqual(result['archive_coverage'][0]['state'], 'partial')
        self.assertEqual(result['gaps'][1]['reason'], 'pbh_recruitment_attachment_date_unavailable')
        self.assertEqual(result['archive_coverage'][0]['pages'][0]['undated_attachments'], 1)
        self.assertEqual([item['url'] for item in result['publications']], [SELECTION])

    def test_undated_alias_requires_exact_act_and_complete_attachment_links(self):
        dated = attachment('Comunicado publicado', '04/11/2026', file=FILE)
        alias = attachment('Alias', 'nenhum', file=FILE)
        self.bodies[CONTEST] = detail(CONTEST_MODE, '29/03/2025', '', attachments=[dated, alias])
        result = scan_pbh_recruitment(HOME, WINDOW, self.fetch, PROFILE)
        self.assertEqual([p['title'] for p in result['publications'] if p['url'] == CONTEST], ['Comunicado publicado'])
        self.assertEqual(result['archive_coverage'][0]['pages'][0]['undated_aliases'], 1)
        self.assertEqual(result['archive_coverage'][0]['pages'][0]['undated_attachments'], 0)

    def test_ambiguous_act_date_and_repeated_pdf_alone_remain_undated(self):
        shared_file = attachment('Modelo', '04/11/2026', act=None, file=FILE)
        for rows in (
            [attachment('Publicado', '04/11/2026', file=FILE), attachment('Alias parcial', 'nenhum')],
            [attachment('Publicado', '04/11/2026', file=FILE), attachment('Repetido', '05/11/2026', file=FILE),
             attachment('Alias', 'nenhum', file=FILE)],
            [shared_file, attachment('Modelo', 'nenhum', act=None, file=FILE)],
        ):
            with self.subTest(rows=rows):
                self.bodies[CONTEST] = detail(CONTEST_MODE, '29/03/2025', '', attachments=rows)
                result = scan_pbh_recruitment(HOME, WINDOW, self.fetch, PROFILE)
                page = result['archive_coverage'][0]['pages'][0]
                self.assertEqual((page['undated_attachments'], page['undated_aliases']), (1, 0))


if __name__ == '__main__':
    unittest.main()
