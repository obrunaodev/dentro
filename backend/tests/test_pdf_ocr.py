import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter
from app.pdf_text import extract_pdf
from app.pdf_ocr import recognize_page

FIXTURES = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors'


class OCRTest(unittest.TestCase):
    def test_literal_quotes_do_not_merge_tesseract_word_rows(self):
        from app.pdf_ocr import _recognized_lines
        data = b'page_num\tblock_num\tpar_num\tline_num\tconf\ttext\n1\t1\t1\t1\t80\t"\n1\t1\t1\t1\t90\tAnalista\n'
        self.assertEqual(_recognized_lines(data), ('" Analista', 85.0))

    def test_oversized_word_becomes_a_recoverable_ocr_validation_error(self):
        import csv
        from app.pdf_ocr import _recognized_lines
        data = b'page_num\tblock_num\tpar_num\tline_num\tconf\ttext\n1\t1\t1\t1\t80\t' + b'A' * (csv.field_size_limit() + 1)
        with self.assertRaisesRegex(ValueError, 'Malformed OCR word data'):
            _recognized_lines(data)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = patch.dict(os.environ, {'DENTRO_DATA_DIR': folder.name})
        environment.start()
        self.addCleanup(environment.stop)

    @unittest.skipUnless(shutil.which('pdftoppm') and shutil.which('tesseract'), 'OCR binaries required')
    def test_more_than_twenty_scanned_pages_resume_from_the_cached_batch(self):
        writer = PdfWriter()
        for _ in range(21):
            writer.append(str(FIXTURES / 'scanned_official_act.pdf'))
        path = self.folder / 'long-scanned.pdf'
        with path.open('wb') as stream:
            writer.write(stream)
        first_status, first_pages = extract_pdf(str(path))
        self.assertEqual(first_status, 'extracted_partial')
        self.assertEqual(len(first_pages), 20)
        second_status, second_pages = extract_pdf(str(path))
        self.assertEqual(second_status, 'extracted')
        self.assertEqual([page['page'] for page in second_pages], list(range(1, 22)))
        self.assertTrue(all('CONCURSO' in page['text'] for page in second_pages))

    @unittest.skipUnless(shutil.which('pdftoppm') and shutil.which('tesseract'), 'OCR binaries required')
    def test_real_scanned_official_publication_is_read_in_portuguese(self):
        status, pages = extract_pdf(str(FIXTURES / 'scanned_official_act.pdf'))
        self.assertEqual(status, 'extracted')
        self.assertEqual(pages[0]['extraction_method'], 'ocr')
        self.assertIn('CONCURSO', pages[0]['text'])
        self.assertIn('SERVIDORES', pages[0]['text'])
        self.assertGreater(pages[0]['ocr_confidence'], 75)

    @unittest.skipUnless(shutil.which('pdftoppm') and shutil.which('tesseract'), 'OCR binaries required')
    def test_mixed_pdf_keeps_original_page_numbers_and_reads_the_scanned_page(self):
        writer = PdfWriter()
        writer.append(str(FIXTURES / 'mg_two_pages.pdf'))
        writer.append(str(FIXTURES / 'scanned_official_act.pdf'))
        path = self.folder / 'mixed.pdf'
        with path.open('wb') as stream:
            writer.write(stream)
        status, pages = extract_pdf(str(path))
        self.assertEqual(status, 'extracted')
        self.assertEqual([page['page'] for page in pages], [1, 2, 3])
        self.assertEqual(pages[-1]['extraction_method'], 'ocr')
        self.assertIn('CONCURSO', pages[-1]['text'])

    def test_cached_ocr_does_not_repeat_the_render_or_engine_request(self):
        path = self.folder / 'sample.pdf'
        path.write_bytes(b'%PDF public fixture')
        requests = []
        def run(command):
            requests.append(command)
            return (b'level\tpage_num\tblock_num\tpar_num\tline_num\tconf\ttext\n'
                    b'5\t1\t1\t1\t1\t95\tConcurso\n') if command[0] == 'tesseract' else b''
        with patch('app.pdf_ocr.shutil.which', side_effect=lambda command: command):
            first = recognize_page(str(path), 1, run)
            second = recognize_page(str(path), 1, run)
        self.assertEqual(first['text'], second['text'])
        self.assertFalse(first['cached'])
        self.assertTrue(second['cached'])
        self.assertEqual(len(requests), 2)
        self.assertEqual(first['confidence'], 95)

    def test_cached_only_reads_finished_pages_without_starting_more_ocr(self):
        path = self.folder / 'sample.pdf'
        path.write_bytes(b'%PDF public fixture')
        requests = []
        def run(command):
            requests.append(command)
            return (b'page_num\tblock_num\tpar_num\tline_num\tconf\ttext\n'
                    b'1\t1\t1\t1\t95\tConcurso\n') if command[0] == 'tesseract' else b''
        with patch('app.pdf_ocr.shutil.which', side_effect=lambda command: command):
            self.assertIsNone(recognize_page(str(path), 1, run, cached_only=True))
            self.assertEqual(requests, [])
            recognize_page(str(path), 1, run)
            self.assertTrue(recognize_page(str(path), 1, run, cached_only=True)['cached'])
            self.assertIsNone(recognize_page(str(path), 2, run, cached_only=True))
            self.assertEqual(len(requests), 2)

    def test_low_quality_ocr_retries_a_different_page_layout_and_caches_the_best(self):
        path = self.folder / 'layout.pdf'
        path.write_bytes(b'%PDF layout fixture')
        modes = []
        def run(command):
            if command[0] != 'tesseract':
                return b''
            mode = command[command.index('--psm') + 1]
            modes.append(mode)
            text = 'ilegivel' if mode == '3' else 'CONCURSO PUBLICO CARGOS TECNOLOGIA INFORMACAO INSCRICOES ABERTAS'
            confidence = '20' if mode == '3' else '95'
            return ('page_num\tblock_num\tpar_num\tline_num\tconf\ttext\n1\t1\t1\t1\t' + confidence + '\t' + text + '\n').encode()
        with patch('app.pdf_ocr.shutil.which', side_effect=lambda command: command):
            result = recognize_page(str(path), 1, run)
            cached = recognize_page(str(path), 1, run)
        self.assertEqual(modes, ['3', '6'])
        self.assertIn('TECNOLOGIA', result['text'])
        self.assertEqual(result['confidence'], 95)
        self.assertTrue(cached['cached'])
