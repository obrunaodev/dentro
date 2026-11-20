"""Validate exact original notice dates and qualified supplement search results."""
from datetime import date
from io import BytesIO
import unittest
from zipfile import ZipFile

from rebuild.listings.range_camara_journal import ENTRY, ORIGIN, _primary
from rebuild.listings.range_camara_recruitment import _original, _path_date, _require_signed_heading
from rebuild.listings.range_camara_supplements import FORM_URL, _missing, controls, scan_camara_supplements
from rebuild.listings.range_http import Response, SourceFailure
from rebuild.listings.official_word_text import paragraphs


def response(url, html):
    return Response(url, html.encode(), 200, {'content-type': 'text/html'})


class PublicIndexesTests(unittest.TestCase):
    def test_word_original_controls_signed_date_even_if_link_implies_next_day(self):
        main = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
        lines = ['CÂMARA DOS DEPUTADOS', 'EDITAL Nº 12 – CÂMARA DOS DEPUTADOS, DE 1º DE JUNHO DE 2026']
        document = ''.join(f'<w:p><w:r><w:t>{line}</w:t></w:r></w:p>' for line in lines)
        data = BytesIO()
        with ZipFile(data, 'w') as package:
            package.writestr('word/document.xml', f'<w:document xmlns:w="{main}"><w:body>{document}</w:body></w:document>')
        url = ORIGIN + '/edital-12-2-de-junho-de-2026'
        docx = Response(url, data.getvalue(), 200,
                        {'content-type': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'})
        row = _original({'url': url, 'issuer_code': 'cd', 'serial': '12', 'year': 2026},
                        response(ORIGIN, ''), _path_date(url), lambda *a, **kw: docx)
        self.assertEqual((row['date'], row['filename_date'], row['date_origin']),
                         ('2026-06-01', '2026-06-02', 'original_act_heading'))
        with self.assertRaises(SourceFailure):
            paragraphs(b'not a document')

    def test_routing_typo_requires_printed_full_cohort_and_matching_acronym(self):
        record = {'serial': '18', 'year': 2026, 'cohort': 'Concurso Analista Técnico Federal', 'issuer_code': 'cd/aft'}
        first = ('CÂMARA!DOS!DEPUTADOS!\nCARGO!DE!ANALISTA!TÉCNICO!FEDERAL!\n'
                 'EDITAL!Nº!18!–!CD/ATF,!DE!4!DE!SETEMBRO!DE!2026!')
        self.assertEqual(_require_signed_heading(first, record, None), (date(2026, 9, 4), 'cd/atf'))
        with self.assertRaises(SourceFailure):
            _require_signed_heading(first.replace('TÉCNICO!', ''), record, None)

    def test_numbered_header_and_signed_dateline_win_over_cross_references(self):
        record = {'serial': '6', 'year': 2026, 'issuer_code': 'cd'}
        body = ('CÂMARA DOS DEPUTADOS\nEDITAL CD/SORTEIO Nº 6/2026\nEm cumprimento ao\n'
                'EDITAL Nº 1 – CÂMARA DOS DEPUTADOS, DE 2 DE OUTUBRO DE 2026\n'
                'Brasília, 8 de outubro de 2026.\nANEXO II\nBrasília, 2 de outubro de 2026.')
        self.assertEqual(_require_signed_heading(body, record, None), (date(2026, 10, 8), 'cd/sorteio'))
        with self.assertRaises(SourceFailure):
            _require_signed_heading(body, dict(record, serial='1'), None)
        with self.assertRaises(SourceFailure):
            _require_signed_heading(body.replace('Brasília, 8', 'Referência de 8'), record, None)

    def test_supplement_options_must_match_the_official_form(self):
        options = '<option value="">---</option><option value="1">Suplemento</option>' + ''.join(
            f'<option value="{i}">Suplemento - {chr(ord("A") + i - 2)}</option>' for i in range(2, 27))
        markup = ('<script>f.action = "dc_20b.asp";</script><form id="frm_dcd" method="post">'
                  '<select id="selCodColecaoCsv" name="selCodColecaoCsv"><option value="D" selected>'
                  'Diários da Câmara dos Deputados</option></select>'
                  f'<select id="txSuplemento" name="txSuplemento">{options}</select>'
                  '<input name="Datain"></form>')
        self.assertEqual(controls(response(FORM_URL, markup)), tuple(range(1, 27)))
        with self.assertRaisesRegex(SourceFailure, 'camara_journal_supplement_controls_unqualified'):
            controls(response(FORM_URL, markup.replace('Suplemento - A', 'Suplemento - B')))

        def fetch(url, *, parent):
            if url == FORM_URL:
                return response(url, markup)
            if '18%2F11%2F2026' in url and url.endswith('=26'):
                raise SourceFailure('http_503')
            return response(url, '<body><p>Documento não encontrado no Banco de Dados. Verifique '
                            f'<a href="{ENTRY}">no calendário da respectiva coleção</a>'
                            ' se existe documento na data pesquisada.</p></body>')

        result = {'archive_coverage': [], 'editions': [], 'gaps': []}
        profile = {'navigation': (ENTRY, FORM_URL, None)}
        scan_camara_supplements((date(2026, 11, 17), date(2026, 11, 18)), fetch, profile, result)
        self.assertEqual([(day['date'], len(day['volumes'])) for day in result['archive_coverage']],
                         [('2026-11-17', 26), ('2026-11-18', 25)])
        self.assertEqual([(gap['date'], gap['volume'], gap['reason']) for gap in result['gaps']],
                         [('2026-11-18', 26, 'http_503')])
        scan_camara_supplements((date(2026, 11, 17), date(2026, 11, 19)), fetch, profile, result)
        self.assertEqual(result['gaps'][-1]['reason'], 'camara_journal_supplement_window_out_of_budget')

    def test_supplement_absence_must_be_exact_and_viewer_carries_volume(self):
        url = ORIGIN + '/dc_20b.asp?selCodColecaoCsv=D&Datain=17%2F11%2F2026&txSuplemento=1'
        markup = ('<body><p>Documento não encontrado no Banco de Dados. <br> Verifique '
                  f'<a href="{ENTRY}">no calendário da respectiva coleção</a>'
                  ' se existe documento na data pesquisada.</p></body>')
        self.assertTrue(_missing(response(url, markup), url))
        self.assertFalse(_missing(response(url, markup.replace(ENTRY, ORIGIN + '/')), url))
        pdf = 'DCD0020261117S00180000.PDF'
        viewer = ORIGIN + f'/montaPdf.asp?narquivo={pdf}&npagina='
        follow = response(viewer, f'<meta http-equiv="refresh" content="1; URL={ORIGIN}/Imagem/d/pdf/{pdf}">')
        day = date(2026, 11, 17)
        self.assertIn('Suplemento', _primary(follow, day, supplement=1)['title'])
        with self.assertRaisesRegex(SourceFailure, 'camara_journal_viewer_identity_mismatch'):
            _primary(follow, day, supplement=2)

    def test_link_date_is_only_a_hint_until_the_original_matches(self):
        day = date(2026, 11, 17)
        self.assertEqual(_path_date(ORIGIN + '/edital-8-de-17-de-novembro-de-2026'), day)
        record = {'issuer_code': 'cd/plf', 'serial': '8', 'year': 2026}
        original = 'CÂMARA DOS DEPUTADOS\nEDITAL Nº 8 – CD/PLF, DE 17 DE NOVEMBRO DE 2026'
        _require_signed_heading(original, record, day)
        with self.assertRaisesRegex(SourceFailure, 'camara_recruitment_original_heading_mismatch'):
            _require_signed_heading(original, record, date(2026, 11, 18))
        with self.assertRaisesRegex(SourceFailure, 'camara_recruitment_original_heading_mismatch'):
            _require_signed_heading(original.replace('CD/PLF', 'CD'), record, day)

if __name__ == '__main__':
    unittest.main()
