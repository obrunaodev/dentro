import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.pdf_text import ExtractionError, extract_pdf


class PdfExtractionTest(unittest.TestCase):
    def test_native_extraction_does_not_silently_stop_at_one_thousand_pages(self):
        text = 'Publicacao oficial com texto digital suficiente para leitura completa.'
        with patch('app.pdf_text.shutil.which', return_value='/usr/bin/pdftotext'), \
             patch('app.pdf_text._bounded_output', return_value=((text + '\f') * 1001).encode()) as output:
            status, pages = extract_pdf('/private/long.pdf')
        self.assertEqual(status, 'extracted')
        self.assertEqual(len(pages), 1001)
        self.assertNotIn('-l', output.call_args.args[0])
        self.assertIn('-layout', output.call_args.args[0])
    def test_missing_binary_is_explicit(self):
        with patch('app.pdf_text.shutil.which', return_value=None), \
             patch('app.pdf_text.importlib.util.find_spec', return_value=None):
            with self.assertRaisesRegex(ExtractionError, 'não está instalado'):
                extract_pdf('/private/test.pdf')

    def test_fallback_uses_pypdf_when_poppler_is_absent(self):
        with patch('app.pdf_text.shutil.which', return_value=None), \
             patch('app.pdf_text.importlib.util.find_spec', return_value=True), \
             patch('app.pdf_text._bounded_output', return_value=b'Primeira pagina com texto digital suficiente para uma leitura completa.\fSegunda pagina com texto digital suficiente para uma leitura completa.\f') as run:
            status, pages = extract_pdf('/private/test.pdf')
        self.assertEqual(status, 'extracted')
        self.assertEqual([page['page'] for page in pages], [1, 2])
        self.assertEqual(run.call_args.args[0][-1], '/private/test.pdf')

    def test_page_boundaries_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / 'pdftotext'
            executable.write_text('#!/bin/sh\nprintf "Primeira pagina com texto digital suficiente para uma leitura completa.\\fSegunda pagina com texto digital suficiente para uma leitura completa.\\f"\n')
            executable.chmod(0o700)
            with patch('app.pdf_text.shutil.which', return_value=str(executable)):
                status, pages = extract_pdf('/private/test.pdf')
            self.assertEqual(status, 'extracted')
            self.assertEqual(pages, [{'page': 1, 'text': 'Primeira pagina com texto digital suficiente para uma leitura completa.'},
                                     {'page': 2, 'text': 'Segunda pagina com texto digital suficiente para uma leitura completa.'}])

    def test_image_only_pdf_is_marked_for_ocr(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / 'pdftotext'
            executable.write_text('#!/bin/sh\nprintf "\\f"\n')
            executable.chmod(0o700)
            with patch('app.pdf_text.shutil.which', return_value=str(executable)):
                self.assertEqual(extract_pdf('/private/scanned.pdf'), ('needs_ocr', []))


if __name__ == '__main__':
    unittest.main()
