"""Regress independent reconciliation of the advertised and acquired DCD hosts."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from range_camara_journal_receipt import ORIGIN, VIEWER, verify_camara_edition
from range_receipt import Bodies, digest


class CamaraJournalReceiptTests(TestCase):
    def test_legacy_advertisement_requires_current_same_issue_and_exact_receipt(self):
        filename = 'DCD0020261113001980000.PDF'
        path = '/Imagem/d/pdf/' + filename
        legacy = 'https://imagem.camara.gov.br' + path
        canonical = ORIGIN + path
        viewer = VIEWER + f'?narquivo={filename}&npagina='
        viewer_html = f'<meta http-equiv="Refresh" content="1; URL=http://Imagem.camara.gov.br{path}#page=">'.encode()
        key = digest(viewer_html)
        edition = {'date': '2026-11-13', 'url': viewer, 'title': 'Diário da Câmara dos Deputados nº 198',
                   'id': digest(canonical.encode()), 'pdf_url': canonical, 'pdf_advertised_url': legacy,
                   'pdf_parent': viewer, 'pdf_final_url': canonical}
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / key).write_bytes(viewer_html)
            receipts = {viewer: ('calendar redirect', key), canonical: (viewer, digest(b'document'))}
            verify_camara_edition(edition, receipts, Bodies(directory))
            changed = dict(edition, pdf_url=legacy, pdf_final_url=legacy, id=digest(legacy.encode()))
            with self.assertRaisesRegex(ValueError, 'PDF does not match the retained viewer'):
                verify_camara_edition(changed, receipts, Bodies(directory))
            receipts[canonical] = ('unrelated viewer', digest(b'document'))
            with self.assertRaisesRegex(ValueError, 'PDF does not match the retained viewer'):
                verify_camara_edition(edition, receipts, Bodies(directory))
