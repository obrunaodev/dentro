"""Validate exact original notice dates and qualified supplement search results."""
from datetime import date
import unittest

from rebuild.listings.range_camara_journal import ENTRY, ORIGIN, _primary
from rebuild.listings.range_camara_recruitment import _path_date, _require_signed_heading
from rebuild.listings.range_camara_supplements import FORM_URL, _missing, controls
from rebuild.listings.range_http import Response, SourceFailure


def response(url, html):
    return Response(url, html.encode(), 200, {'content-type': 'text/html'})


class PublicIndexesTests(unittest.TestCase):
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
