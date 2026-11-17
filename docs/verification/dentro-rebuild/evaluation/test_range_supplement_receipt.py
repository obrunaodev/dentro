"""Check independent supplemental receipt validation with synthetic publisher responses."""
from hashlib import sha256
import unittest

from range_supplement_receipt import (BASF, BASF_PATH, SENATE_HOME, TCU, TCU_ENTRY, supplement_documents,
                                      supplement_kind, supplement_pdf)


DAY = '2026-11-03'
BASF_LISTING = SENATE_HOME.rstrip('/') + BASF_PATH + '?datep=03%2F11%2F2026'
BASF_PDF = SENATE_HOME + 'transparencia/SECRH/BASF/2026/11nov/Bap1000_1.pdf'
BTCU_LISTING = TCU_ENTRY + f'?dataPublicacaoInicial={DAY}&dataPublicacaoFinal={DAY}'
BTCU_PDF = 'https://btcu.apps.tcu.gov.br/api/obterDocumentoPdf/123'


def _tcu_page(row_date, count='1 - 1 de 1'):
    return (f'<article><input type="date" id="startDate" value="{DAY}">'
            f'<input type="date" id="endDate" value="{DAY}"><input id="header" min="1" max="1" value="1">'
            f'<p>{count}</p><table data-slot="table"><thead><tr><th>Caderno</th><th>Edição Nº</th>'
            f'<th>Data de Publicação</th><th>Assunto</th></tr></thead><tbody><tr><td>Administrativo</td>'
            f'<td><a href="{BTCU_PDF.replace("https:", "http:")}">123/2026</a></td>'
            f'<td>{row_date}</td><td>Matérias administrativas</td></tr></tbody></table></article>').encode()


class SupplementalReceiptTests(unittest.TestCase):
    def test_basf_inventory_requires_matching_date_query_and_official_pdf(self):
        self.assertEqual(supplement_kind('federal-legislative', BASF_LISTING), BASF)
        self.assertIsNone(supplement_kind('oversight-directory', BASF_LISTING))
        raw = f'<div id="umBASF"><iframe src="{BASF_PDF}"></iframe></div>'.encode()
        self.assertEqual(supplement_documents(BASF, BASF_LISTING, raw, DAY), {BASF_PDF: sha256(BASF_PDF.encode()).hexdigest()})
        with self.assertRaises(ValueError):
            supplement_documents(BASF, BASF_LISTING, raw, '2026-11-04')
        with self.assertRaises(ValueError):
            supplement_documents(BASF, BASF_LISTING, raw.replace(b'/11nov/', b'/10out/'), DAY)
        empty = b'<div id="zeroBASF">N&atilde;o encontrado boletim para a data informada.</div>'
        self.assertEqual(supplement_documents(BASF, BASF_LISTING, empty, DAY), {})
        with self.assertRaises(ValueError):
            supplement_documents(BASF, BASF_LISTING, empty.replace(b'</div>', b'<iframe></iframe></div>'), DAY)

    def test_tcu_pdf_and_complete_same_date_inventory(self):
        self.assertEqual(supplement_kind('oversight-directory', BTCU_LISTING), TCU)
        self.assertTrue(supplement_pdf(TCU, BTCU_PDF))
        self.assertFalse(supplement_pdf(TCU, BTCU_PDF + '/unexpected.pdf'))
        self.assertEqual(supplement_documents(TCU, BTCU_LISTING, _tcu_page('03/11/2026'), DAY),
                         {BTCU_PDF: sha256(BTCU_PDF.encode()).hexdigest()})
        for malformed in (_tcu_page('04/11/2026'), _tcu_page('03/11/2026', '1 - 1 de 10')):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                supplement_documents(TCU, BTCU_LISTING, malformed, DAY)
