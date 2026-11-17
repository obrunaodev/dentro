from datetime import date
import unittest

from rebuild.listings.range_http import Response
from rebuild.listings.range_pbh_recruitment import ARCHIVE, HOME, MODALITIES, NAVIGATION, scan_pbh_recruitment


WINDOW = date(2026, 11, 2), date(2026, 11, 8)
PROFILE = {'hosts': ['prefeitura.pbh.gov.br']}
CONTEST = HOME + 'saude/oportunidades-de-trabalho/concurso-publico-01-2025'
COMPANY = HOME + 'prodabel/oportunidades-de-trabalho/concurso-publico-01-2024'
SELECTION = HOME + 'saude/oportunidades-de-trabalho/selecao-publica-02-2020'
CONTEST_MODE, SELECTION_MODE = MODALITIES
LINK = 'https://dom-web.pbh.gov.br/visualizacao/ato/12345'


def index(mode='All', *, start='', end='', entries=(), count=None):
    options = ''.join(f'<option value="{value}" {"selected" if mode == value else ""}>{value}</option>'
                      for value in ('All', *MODALITIES, 'Processo Seletivo Simplificado'))
    contents = ''.join(f'<a href="{url}">{title} - {mode}</a>' for url, title in entries)
    if contents:
        contents = (f'<div class="view-content">{contents}</div><div class="view-footer">'
                    f'Nº de Publicações: {len(entries) if count is None else count}</div>')
    else:
        contents = '<div class="view-empty">Não há resultado para a pesquisa.</div>'
    return f'''<div class="view-id-programas_e_projetos view-display-id-page_8">
      <form class="views-exposed-form" action="/oportunidades-de-trabalho" method="get">
        <select name="filtro_orgao"><option value="All" selected>Todos</option></select>
        <select name="field_situacao_processo_seletivo_value"><option value="All" selected>Todos</option></select>
        <select name="field_modalidade_value">{options}</select>
        <input type="date" name="field_data_de_publicacao_value[min]" value="{start}">
        <input type="date" name="field_data_de_publicacao_value[max]" value="{end}">
      </form>{contents}</div>'''


def detail(mode, published, row_date):
    return f'''<div>
      <p>criado em 04/11/2026 - atualizado em 05/11/2026</p>
      <span class="lbl-licitacao">DATA DA PUBLICAÇÃO: {published}</span>
      <span class="lbl-licitacao">MODALIDADE: {mode}</span>
      <div class="views-field-field-historico-da-licitacao"><table data-striping="1">
        <tr><th>Título</th><th>Link</th><th>Arquivo</th><th>Data</th></tr>
        <tr><td>Nomeação</td><td><a href="/taxonomy/term/4597">Ícone</a>
        <a href="{LINK}" target="_blank">Ato</a></td><td></td><td>{row_date}</td></tr>
      </table></div></div>'''


class TestPBHRecruitment(unittest.TestCase):
    def setUp(self):
        self.bodies = {node: f'<a href="{child}">Navegação</a>'
                       for node, child in zip((HOME, *NAVIGATION), NAVIGATION)}
        self.bodies[HOME] += f'<a href="{ARCHIVE}">Oportunidades de Trabalho</a>'
        self.bodies.update({ARCHIVE: index(), CONTEST: detail(CONTEST_MODE, '29/03/2025', '04/11/2026'),
                            SELECTION: detail(SELECTION_MODE, '03/11/2026', '01/11/2026')})
        self.inventory = ((CONTEST, 'Saúde'), (COMPANY, 'Prodabel'))
        self.queried = []

    def fetch(self, url, *, parent=None):
        from urllib.parse import parse_qs, urlsplit

        self.queried.append((url, parent))
        if not url.startswith(ARCHIVE + '?'):
            body = self.bodies[url]
        else:
            self.assertEqual(parent, ARCHIVE)
            filters = parse_qs(urlsplit(url).query)
            mode, = filters['field_modalidade_value']
            entries = self.inventory if mode == CONTEST_MODE else ((SELECTION, 'Saúde'),)
            if len(filters) == 1:
                body = index(mode, entries=entries, count=self.roster_count if mode == CONTEST_MODE else None)
            else:
                body = index(mode, start=self.echo_start, end='2026-11-08',
                             entries=() if mode == CONTEST_MODE else entries)
        return Response(url, body.encode(), 200, {})

    roster_count = None
    echo_start = '2026-11-02'

    def test_separates_edital_and_attachment_dates_and_excludes_company(self):
        result = scan_pbh_recruitment(HOME, WINDOW, self.fetch, PROFILE)
        self.assertEqual(result['editions'], [])
        self.assertEqual([gap['reason'] for gap in result['gaps']],
                         ['pbh_recruitment_retention_and_other_channels_unverified'])
        self.assertEqual([(p['date_origin'], p['date'], p['url']) for p in result['publications']],
                         [('pbh_attachment_table', '2026-11-04', CONTEST),
                          ('pbh_edital_publication_date', '2026-11-03', SELECTION)])
        self.assertEqual(result['publications'][0]['attachment_urls'], [LINK])
        self.assertEqual(result['archive_coverage'][0]['query']['result_count'], 0)
        self.assertEqual(result['archive_coverage'][0]['excluded_company_urls'], [COMPANY])
        self.assertEqual([c['state'] for c in result['archive_coverage']], ['observed', 'observed'])
        self.assertFalse(any(url == COMPANY for url, _ in self.queried))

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


if __name__ == '__main__':
    unittest.main()
