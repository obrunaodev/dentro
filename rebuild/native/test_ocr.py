"""CPU-only OCR I/O and crop-coordinate regressions on retained fixtures."""
import hashlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image

from rebuild.native.adapter import NativeExtractionError
from rebuild.native.ocr import ocr_page, inspect_ocr, _languages, _word, _words, FIELDS

FIXTURE = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/scanned_official_act.pdf'


class OCRAdapterTests(unittest.TestCase):
    def test_actual_metadata_profile_hashes_selected_traineddata(self):
        profile = inspect_ocr()
        self.assertEqual(set(profile), {'tool_versions', 'configuration', 'selected_languages', 'available_languages',
                                       'traineddata', 'traineddata_manifest_sha256'})
        self.assertEqual(profile['selected_languages'], ['por', 'eng'])
        self.assertTrue(set(profile['selected_languages']) <= set(profile['available_languages']))
        listing = subprocess.run([shutil.which('tesseract'), '--list-langs'], check=True, capture_output=True, text=True, timeout=5).stdout
        root = Path(listing.split('"')[1])
        for entry in profile['traineddata']:
            raw = (root / (entry['language'] + '.traineddata')).read_bytes()
            self.assertEqual((entry['bytes'], entry['sha256']), (len(raw), hashlib.sha256(raw).hexdigest()))
        self.assertEqual(len(profile['traineddata_manifest_sha256']), 64)
        self.assertEqual(profile, inspect_ocr())

    def test_missing_or_ambiguous_language_metadata_fails_closed(self):
        for raw in (b'', b'bad', b'List of available languages in "/tmp" (1):\neng\n',
                    b'List of available languages in "/tmp" (2):\npor\npor\n',
                    b'List of available languages in "/tmp" (2):\npor\n../eng\n'):
            with self.subTest(raw=raw), self.assertRaises(NativeExtractionError):
                _languages(raw)

    def test_actual_scan_has_exact_hash_versions_and_unaccepted_words(self):
        raw = FIXTURE.read_bytes()
        launch = subprocess.Popen
        limits = []

        def observe(command, *args, **kwargs):
            if Path(command[0]).name == 'tesseract' and command[-1] == 'tsv':
                limits.append(kwargs['env'].get('OMP_THREAD_LIMIT'))
            return launch(command, *args, **kwargs)

        with patch('rebuild.native.adapter.subprocess.Popen', side_effect=observe):
            result = ocr_page(raw, 1)
        self.assertEqual(limits, ['1'])
        self.assertEqual(result['document_sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual((result['page'], result['page_count']), (1, 1))
        self.assertEqual(result['configuration']['languages'], 'por+eng')
        self.assertEqual(result['method']['name'], 'tesseract-tsv')
        self.assertRegex(result['tool_versions']['tesseract'], r'^\d+\.\d+\.\d+$')
        self.assertRegex(result['tool_versions']['pdftoppm'], r'^\d+\.\d+\.\d+$')
        self.assertEqual(len(result['render_sha256']), 64)
        self.assertIn('CONCURSO', [word['text'] for word in result['words']])
        self.assertEqual(result['state'], 'ocr_candidate')
        self.assertNotIn('accepted', result)
        self.assertEqual([word['order'] for word in result['words']], list(range(len(result['words']))))

    def test_actual_crop_maps_words_back_to_full_page_coordinates(self):
        result = ocr_page(FIXTURE.read_bytes(), 1, (180, 130, 450, 165))
        self.assertIn('CONCURSO', [word['text'] for word in result['words']])
        self.assertEqual(result['requested_crop'], [180.0, 130.0, 450.0, 165.0])
        actual = result['rendering']['crop_pdf_points']
        self.assertLessEqual(actual[0], 180)
        self.assertLessEqual(actual[1], 130)
        self.assertGreaterEqual(actual[2], 450)
        self.assertGreaterEqual(actual[3], 165)
        for word in result['words']:
            x0, y0, x1, y1 = word['bbox']
            self.assertTrue(actual[0] <= x0 <= x1 <= actual[2])
            self.assertTrue(actual[1] <= y0 <= y1 <= actual[3])
        self.assertTrue(all(word['bbox'][0] >= 179 for word in result['words']))

    def test_pixel_mapping_includes_crop_offset_and_preserves_raw_confidence(self):
        rendering = {'crop_pixels': [100, 200, 400, 500], 'cropped_pixel_width': 300, 'cropped_pixel_height': 300}
        row = {'left': '10', 'top': '20', 'width': '30', 'height': '40', 'text': 'word', 'conf': '81.2345'}
        self.assertEqual(_word(row, 0, rendering, .5, .25),
                         {'order': 0, 'text': 'word', 'confidence': 81.2345, 'bbox': [55, 55, 70, 65]})

    def test_invalid_inputs_and_crop_bounds(self):
        raw = FIXTURE.read_bytes()
        for page in (0, 2, True, '1'):
            with self.subTest(page=page), self.assertRaises(NativeExtractionError):
                ocr_page(raw, page)
        for crop in ((-1, 0, 10, 10), (0, 0, 1000, 10), (1, 2, 1, 3), (0, 0, float('nan'), 1),
                     (0, 0, True, 1), [0, 0, 10, 10], (0, 0, 10)):
            with self.subTest(crop=crop), self.assertRaises(NativeExtractionError):
                ocr_page(raw, 1, crop)
        for malformed in (b'', b'%PDF-1.7\nbroken\n%%EOF', raw[:-40]):
            with self.assertRaises(NativeExtractionError):
                ocr_page(malformed, 1)

    def test_process_boundary_failure_never_returns_a_candidate(self):
        with patch('rebuild.native.ocr.shutil.which', return_value=None):
            with self.assertRaisesRegex(NativeExtractionError, 'Installed Poppler'):
                ocr_page(FIXTURE.read_bytes(), 1)

    def test_actual_failed_engine_process_never_returns_a_candidate(self):
        original = shutil.which
        def executable(name):
            return '/bin/false' if name == 'tesseract' else original(name)
        with patch('rebuild.native.ocr.shutil.which', side_effect=executable):
            with self.assertRaisesRegex(NativeExtractionError, 'Native tool rejected'):
                ocr_page(FIXTURE.read_bytes(), 1)

    def test_wrong_raster_dimensions_fail_at_actual_process_boundary(self):
        image = io.BytesIO()
        Image.new('RGB', (50, 50), 'white').save(image, format='PNG')
        original = subprocess.Popen
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder) / 'wrong_raster.py'
            fake.write_text('import sys\nsys.stdout.buffer.write(' + repr(image.getvalue()) + ')\n')
            def launch(command, *args, **kwargs):
                if command[0].endswith('/pdftoppm') and '-v' not in command:
                    command = [sys.executable, str(fake)]
                return original(command, *args, **kwargs)
            with patch('rebuild.native.adapter.subprocess.Popen', side_effect=launch):
                with self.assertRaisesRegex(NativeExtractionError, 'raster dimensions disagree'):
                    ocr_page(FIXTURE.read_bytes(), 1)

    def test_malformed_tsv_and_outside_word_boxes_are_rejected(self):
        rendering = {'crop_pixels': [0, 0, 10, 10], 'cropped_pixel_width': 10, 'cropped_pixel_height': 10}
        for raw in (b'bad\n', b'\xff', ('\t'.join(FIELDS) + '\n5\t1\t1\t1\t1\t1\t9\t0\t5\t2\t90\tx\n').encode(),
                    ('\t'.join(FIELDS) + '\n5\t2\t1\t1\t1\t1\t0\t0\t5\t2\t90\tx\n').encode()):
            with self.subTest(raw=raw), self.assertRaises(NativeExtractionError):
                _words(raw, rendering, 1, 1)


if __name__ == '__main__':
    unittest.main()
