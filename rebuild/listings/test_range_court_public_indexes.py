"""Check exact court, date, and portal status boundaries for judiciary indexes."""
from datetime import date
import unittest

from rebuild.listings.range_dejt_index import DEJT_ROOT, _admin_link, _publisher_route, admin_edition
from rebuild.listings.range_http import Response, SourceFailure
from rebuild.listings.range_tjmg_recruitment import recruitment_panels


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


class TjmgIndexTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
