"""Regress the independent binding between the DEJT index and its public mirror."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from range_dejt_receipt import ADMIN, DEJT, KIND, MIRROR, NOTICES, verify_edition
from range_receipt import Bodies, digest


class DejtReceiptTests(TestCase):
    def test_exact_court_and_disclosure_are_required_in_both_indexes(self):
        pdf = 'https://diario.jt.jus.br/cadernos/Diario_A_10.pdf'
        pages = {
            DEJT: f'<a href="{NOTICES}">Ocorrências</a>'.encode(),
            NOTICES: f'<a href="{MIRROR}">{MIRROR}</a>'.encode(),
            ADMIN: ('<span id="corpo:formulario:tabela-jud"><table><tr><td><span class="af_outputLabel">'
                    '14/08/2025</span></td><td><span class="af_outputLabel">'
                    'Edição 1742/2025 - Caderno do TRT da 10ª Região - Administrativo'
                    '</span></td></tr></table></span>').encode('iso-8859-1'),
            MIRROR: ('<div id="feriadoSel"><fieldset><legend>Cadernos do dia 14/08/2025</legend><table><tr>'
                     '<td>Caderno do TRT da 10ª Região - Administrativo - Edição 1742/2025</td>'
                     '<td><a href="Diario_A_10.pdf">Baixar</a></td></tr></table></fieldset></div>').encode('iso-8859-1'),
        }
        with TemporaryDirectory() as folder:
            store = Path(folder)
            for data in pages.values():
                (store / digest(data)).write_bytes(data)
            sources = {url: (parent, digest(pages[url])) for url, parent in
                       [(DEJT, None), (NOTICES, DEJT), (ADMIN, DEJT), (MIRROR, NOTICES)]}
            sources[pdf] = MIRROR, digest(b'PDF')
            booklet = {'number': '1742', 'year': 2025, 'disclosed_on': '2025-08-14'}
            index = {'kind': KIND, 'court': 'trt10', 'edition': booklet, 'date_basis': 'disclosure_date',
                     'url': ADMIN, 'sha256': sources[ADMIN][1]}
            edition = {'url': MIRROR, 'pdf_url': pdf, 'pdf_final_url': pdf, 'date': '2025-08-14',
                       'date_basis': 'disclosure_date', 'id': digest(b'dejt:trt10:1742/2025'), 'pdf_sha256': sources[pdf][1]}
            result = {'root': {'id': 'federal-labor-judiciary-df'}, 'archive_coverage': [index]}
            verify_edition(edition, result, sources, Bodies(store))
            with self.assertRaisesRegex(ValueError, 'claim differs'):
                verify_edition({**edition, 'date': '2025-08-13'}, result, sources, Bodies(store))
            booklet['disclosed_on'] = '2025-08-13'
            with self.assertRaisesRegex(ValueError, 'absent from their original row'):
                verify_edition(edition, result, sources, Bodies(store))
