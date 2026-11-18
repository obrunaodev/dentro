"""Check exact court, date, and portal status boundaries for judiciary indexes."""
from datetime import date
import unittest

from rebuild.listings.range_dejt_index import (DAILY_MIRROR, DEJT_ROOT, _admin_link, _mirror_pdf,
                                               _pdf_cover, _publisher_route, admin_edition, scan_dejt_body)
from rebuild.listings.range_http import Response, SourceFailure
from rebuild.listings.range_tjmg_recruitment import _dje_copy_dates, _recruitment_documents, recruitment_panels


def response(url, html):
    return Response(url, html.encode(), 200, {'content-type': 'text/html; charset=utf-8'})


class DejtIndexTests(unittest.TestCase):
    def test_uses_labeled_electronic_gazette_service_edge(self):
        origin = 'https://www.trt10.jus.br/'
        service = origin + 'servicos/?pagina=pje/diarios.php'
        shell = response(origin, f'<a href="{service}">Diários Eletrônicos</a>')
        pages = {service: response(service, f'<a href="{DEJT_ROOT}">Acesso ao Diário Eletrônico da Justiça do Trabalho (DEJT)</a>'),
                 DEJT_ROOT: response(DEJT_ROOT, '<title>DEJT</title>')}
        calls = []

        def fetch(url, *, parent):
            calls.append((url, parent))
            return pages[url]

        self.assertEqual(_publisher_route(shell, fetch).url, DEJT_ROOT)
        self.assertEqual(calls, [(service, origin), (DEJT_ROOT, service)])

    def test_exact_administrative_court_and_disclosure_day(self):
        def row(stamp, label):
            return (f'<tr><td><span class="af_outputLabel">{stamp}</span></td>'
                    f'<td><span class="af_outputLabel">{label}</span></td></tr>')

        html = '<span id="corpo:formulario:tabela-jud"><fieldset><legend>Cadernos Judiciários e Administrativos por Tribunal (3)</legend><table>'
        html += row('17/11/2026', 'Edição 4588/2026 - Caderno do TRT da 3ª Região - Administrativo')
        html += row('17/11/2026', 'Edição 4588/2026 - Caderno do TRT da 10ª Região - Administrativo')
        html += row('17/11/2026', 'Edição 4588/2026 - Caderno do TRT da 10ª Região - Judiciário')
        html += '</table></fieldset></span>'
        source = response(DEJT_ROOT, html)
        day = date(2026, 11, 17)
        self.assertEqual(admin_edition(source, 'trt10', (day, day)),
                         {'number': '4588', 'year': 2026, 'disclosed_on': '2026-11-17'})
        with self.assertRaisesRegex(SourceFailure, 'dejt_admin_edition_unverified'):
            admin_edition(source, 'trt1', (day, day))
        week = date(2026, 11, 11), date(2026, 11, 14)
        with self.assertRaisesRegex(SourceFailure, 'dejt_admin_default_date_outside_requested_window'):
            admin_edition(source, 'trt10', week)
        malformed = response(DEJT_ROOT, html.replace('Tribunal (3)', 'Tribunal (4)'))
        with self.assertRaisesRegex(SourceFailure, 'dejt_admin_edition_count_unverified'):
            admin_edition(malformed, 'trt10', (day, day))

    def test_public_administrative_link_discards_session_path(self):
        html = ('<a href="f/n/diariocon;jsessionid=anonymous?pesquisacaderno=A&amp;evento=y">'
                '<img alt="Ler Cadernos Administrativos"></a>')
        self.assertEqual(_admin_link(response(DEJT_ROOT, html)),
                         DEJT_ROOT + 'f/n/diariocon?pesquisacaderno=A&evento=y')
        with self.assertRaisesRegex(SourceFailure, 'dejt_admin_caption_unverified'):
            _admin_link(response(DEJT_ROOT, html.replace('pesquisacaderno=A', 'pesquisacaderno=J')))

    def test_contingency_pdf_requires_same_court_issue_and_date(self):
        issue = {'number': '1325', 'year': 2025, 'disclosed_on': '2025-03-06'}
        body = ('<div id="tituloPagina"><div class="titulo">Diário Eletrônico da Justiça do Trabalho</div>'
                '<div class="titulo">06/03/2025</div></div>'
                '<div id="feriadoSel"><fieldset><legend class="plc-fieldset-legend">Cadernos do dia 06/03/2025</legend>'
                '<table class="tabelaSelecao"><tr><td class="campo">Caderno do TRT da 7ª Região - '
                'Administrativo - Edição 1325/2025</td><td class="campo">'
                '<a href="Diario_A_07.pdf">Baixar</a></td></tr></table></fieldset></div>')
        cover = ('Caderno Administrativo\nTribunal Regional do Trabalho da 7ª Região\n'
                 'DIÁRIO ELETRÔNICO DA JUSTIÇA DO TRABALHO\n'
                 'Nº1325/2025 Data da disponibilização: Quinta-feira, 6 de Março de 2025.')
        self.assertEqual(_mirror_pdf(response(DAILY_MIRROR, body), 'trt7', issue),
                         'https://diario.jt.jus.br/cadernos/Diario_A_07.pdf')
        _pdf_cover(cover, 'trt7', issue)
        for old, new, reason in [('06/03/2025', '05/03/2025', 'day'), ('1325/2025', '1324/2025', 'edition'),
                                 ('Diario_A_07.pdf', 'Diario_J_07.pdf', 'pdf_link')]:
            with self.subTest(reason=reason), self.assertRaisesRegex(SourceFailure, f'dejt_contingency_{reason}_unverified'):
                _mirror_pdf(response(DAILY_MIRROR, body.replace(old, new)), 'trt7', issue)
        for old, new, reason in [('6 de Março', '7 de Março', 'disclosure_day'),
                                 ('Trabalho da 7ª', 'Trabalho da 3ª', 'court_or_edition'),
                                 ('Nº1325', 'Nº1326', 'court_or_edition')]:
            with self.subTest(reason=reason), self.assertRaisesRegex(SourceFailure, f'dejt_pdf_{reason}_unverified'):
                _pdf_cover(cover.replace(old, new), 'trt7', issue)

    def test_contingency_requires_the_official_notice_link(self):
        publisher = response(DEJT_ROOT, '<a href="/dejt/f/n/ocorrencias">Ocorrências</a>')
        calls = []

        def fetch(url, *, parent):
            calls.append((url, parent))
            return response(url, f'<a href="https://example.com/archive">{DAILY_MIRROR}</a>')

        with self.assertRaisesRegex(SourceFailure, 'dejt_contingency_link_unverified'):
            scan_dejt_body(publisher, {}, fetch, 0)
        self.assertEqual(calls, [(DEJT_ROOT + 'f/n/ocorrencias', DEJT_ROOT)])


class TjmgIndexTests(unittest.TestCase):
    def test_dje_copy_requires_printed_availability_day_and_same_contest(self):
        lead = {'date': '2026-11-17', 'contest_identifier': '1/2026'}
        edition = ('Diário do Judiciário Eletrônico/TJMG Administrativo '
                   'Disponibilização: 17 de novembro de 2026\nPublicação: 18 de novembro de 2026')
        pages = [edition, 'Concurso Público - Edital nº 01/2026']
        self.assertEqual(_dje_copy_dates(pages, lead),
                         {'available_on': '2026-11-17', 'published_on': '2026-11-18'})
        with self.assertRaisesRegex(SourceFailure, 'tjmg_recruitment_dje_copy_scope_unverified'):
            _dje_copy_dates(pages, dict(lead, date='2026-11-18'))
        with self.assertRaisesRegex(SourceFailure, 'tjmg_recruitment_dje_copy_scope_unverified'):
            _dje_copy_dates(pages, dict(lead, contest_identifier='2/2026'))

    def test_endpoint_and_status_are_independently_qualified(self):
        url = 'https://www.tjmg.jus.br/portal-tjmg/concursos-e-selecoes/'
        markup = ('<div class="collapsible-header" role="tab" id="t1" aria-controls="p1">Em andamento</div>'
                  '<div role="tabpanel" id="p1" aria-labelledby="t1">'
                  '<a class="link-detail" href="servidores-c-2022.htm">Concurso Servidores - Edital nº 1/2022</a></div>'
                  '<div class="collapsible-header" role="tab" id="t2" aria-controls="p2">Concluídos</div>'
                  '<div role="tabpanel" id="p2" aria-labelledby="t2">'
                  '<a class="link-detail" href="servidores-c-2017.htm">Concurso Servidores - Edital nº 1/2017</a></div>')
        panels = recruitment_panels(response(url, markup))
        self.assertEqual(panels['listed_ongoing'][0]['identifier'], '1/2022')
        self.assertEqual(panels['listed_concluded'][0]['identifier'], '1/2017')
        history = markup.replace('Edital nº 1/2017', 'Editais dos anos 1999/2000')
        self.assertEqual(recruitment_panels(response(url, history))['listed_concluded'][0]['kind'],
                         'legacy_archive_group')
        flagged = markup.replace('Edital nº 1/2022', 'Edital 1/2022 - Anulado parcialmente')
        self.assertEqual(recruitment_panels(response(url, flagged))['listed_ongoing'][0]['scope_flag'],
                         'caption_requires_status_review')
        with self.assertRaisesRegex(SourceFailure, 'tjmg_recruitment_panel_status_unverified'):
            recruitment_panels(response(url, markup.replace('servidores-c-2017.htm', 'servidores-c-2022.htm')))
        with self.assertRaisesRegex(SourceFailure, 'tjmg_recruitment_panel_record_unverified'):
            recruitment_panels(response(url, markup.replace('servidores-c-2022.htm', 'https://example.com/item.htm')))

    def test_active_detail_keeps_opening_and_dated_progress_separate(self):
        home = 'https://www.tjmg.jus.br'
        index = home + '/portal-tjmg/concursos-e-selecoes/'
        record = {'title': 'Concurso Magistratura - Edital 1/2026', 'identifier': '1/2026', 'url': index + 'edital.htm'}
        archive = home + '/portal-tjmg/transparencia/concursos/edital-' + 'A' * 32 + '-00.htm'
        attachment = home + '/lumis/portal/file/fileDownload.jsp?fileId='
        event, opening = attachment + 'B' * 32, attachment + 'C' * 32
        detail = f"""<main id="go-to-main"><article class="article-detail"><div class="article-header"><h1>{record['title']}</h1>
             <h3>Situação - Em andamento</h3></div></article>
             <div class="collapsible-header" role="tab" id="t1" aria-controls="p1">Editais e Documentos</div>
             <div role="tabpanel" id="p1" aria-labelledby="t1"><a class="link-detail" href="{archive}">Ver todos</a></div>
             <div class="collapsible-header" role="tab" id="t2" aria-controls="p2">Andamentos do Concurso</div>
             <div role="tabpanel" id="p2" aria-labelledby="t2">
               <a title="Recurso - DJe 17.11.2026" class="link-download" href="{event}">PDF</a>
               <a title="Link antigo - DJe 17/11" class="link-download" href="{attachment + 'D' * 32}">PDF</a>
               <a title="Link incerto - DJe 17/11/2026 *(DJe 16/11/2026)" href="{attachment + 'E' * 32}">PDF</a>
               <a title="Retificação - DJe 17/11/2026" href="https://example.com/notice.pdf">PDF</a></div></main>"""
        opening_list = f"""<div class="br-jus-tjmg-portal-service-concursos-linkListAll">
            <a title="Edital 01/2026 - DJe 16/1/2026" class="link-download" href="{opening}">Edital</a>
            <ul class="pagination"><li>2</li></ul></div>"""
        pages = {record['url']: response(record['url'], detail), archive: response(archive, opening_list)}
        seen = []

        def fetch(url, *, parent):
            seen.append((url, parent))
            return pages[url]

        result = {'archive_coverage': [], 'publications': [], 'gaps': []}
        day = date(2026, 11, 17)
        _recruitment_documents(fetch, response(index, '<p>Index</p>'), record, (day, day), result)
        self.assertEqual(seen, [(record['url'], index), (archive, record['url'])])
        coverage, = result['archive_coverage']
        self.assertEqual(coverage['status'], 'partial')
        self.assertEqual([lead['url'] for lead in coverage['opening_sources']], [opening])
        self.assertEqual([lead['url'] for lead in result['publications']], [event])
        self.assertEqual(result['publications'][0]['date_origin'], 'tjmg_dje_caption')
        self.assertEqual(result['gaps'][0]['reason'], 'tjmg_recruitment_archive_pagination_unverified')


if __name__ == '__main__':
    unittest.main()
