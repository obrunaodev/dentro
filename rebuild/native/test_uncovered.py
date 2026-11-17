"""Actual CPU evidence for a synthetic native header over retained outlined text."""
import copy
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw
from pypdf import PdfReader, PdfWriter
from rebuild.native.adapter import extract_page, NativeExtractionError
from rebuild.native.ocr import _tools, _geometry, _render, FIELDS
from rebuild.native.uncovered import ocr_uncovered
from rebuild.extraction.validation import decide

FIXTURES = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors'


def mixed_vector_fixture():
    writer = PdfWriter()
    source = writer.add_page(PdfReader(FIXTURES / 'scanned_official_act.pdf').pages[0])
    header = PdfReader(FIXTURES / 'mg_two_pages.pdf').pages[0]
    # Test-only placement in the source's visually blank lower band leaves its
    # original outlined body intact; this is not an official acquired revision.
    source.merge_transformed_page(header, (1, 0, 0, 1, 0, -500))
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def long_native_fixture():
    content = ('BT /F1 .1 Tf 1 790 Td (' + 'X' * 5000 + ') Tj ET').encode()
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
        b'<< /Length ' + str(len(content)).encode() + b' >>\nstream\n' + content + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    raw, offsets = b'%PDF-1.4\n', [0]
    for index, item in enumerate(objects, 1):
        offsets.append(len(raw));raw += str(index).encode() + b' 0 obj\n' + item + b'\nendobj\n'
    start = len(raw)
    raw += b'xref\n0 6\n0000000000 65535 f \n'
    raw += b''.join(f'{offset:010} 00000 n \n'.encode() for offset in offsets[1:])
    return raw + b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + str(start).encode() + b'\n%%EOF\n'


class UncoveredTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = mixed_vector_fixture()
        cls.native = extract_page(cls.raw, 1)
        cls.refs = list(range(len(cls.native['words'])))
        cls.crop = (0, 0, 595.32, 841.92)

    def test_actual_mixed_vector_recovery_binds_original_derived_masks_and_keeps_native(self):
        original_native = copy.deepcopy(self.native)
        renders, engine_input = [], []
        original = subprocess.Popen
        def launch(command, *args, **kwargs):
            if command[0].endswith('/pdftoppm') and '-v' not in command:renders.append(command)
            if command[0].endswith('/tesseract') and command[-1] == 'tsv':engine_input.append(Path(command[1]).read_bytes())
            return original(command, *args, **kwargs)
        with patch('rebuild.native.adapter.subprocess.Popen', side_effect=launch):
            result = ocr_uncovered(self.raw, 1, self.native, self.refs, self.crop)
        self.assertEqual(len(renders), 1)
        self.assertEqual(len(engine_input), 1)
        self.assertEqual(len(self.native['words']), 6)
        self.assertEqual(self.native, original_native)
        self.assertEqual(result['render_sha256'], hashlib.sha256(engine_input[0]).hexdigest())
        self.assertNotEqual(result['original_render_sha256'], result['render_sha256'])
        self.assertEqual(result['document_sha256'], hashlib.sha256(self.raw).hexdigest())
        self.assertEqual(result['method']['name'], 'tesseract-tsv-native-masked')
        self.assertEqual(result['ocr_profile']['selected_languages'], ['por', 'eng'])
        self.assertEqual(len(result['ocr_profile']['traineddata_manifest_sha256']), 64)
        self.assertIn('CONCURSO', [word['text'] for word in result['words']])
        self.assertNotIn('FIRST', [word['text'] for word in result['words']])
        self.assertNotIn('accepted', result)
        self.assertEqual(len(result['derivation']['masks']), 6)
        self.assertTrue(result['derivation']['uncertainties'])
        self.assertTrue(all(row['code'] == 'non_native_overlap_under_mask_unresolved' for row in result['derivation']['uncertainties']))
        self.verify_pixels(result, engine_input[0])

    def verify_pixels(self, result, derived):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'source.pdf'
            path.write_bytes(self.raw)
            deadline = time.monotonic() + 45
            tools, _ = _tools(deadline)
            width, height = _geometry(path, 1, tools['pdfinfo'], deadline)
            original, rendering, _, _ = _render(path, 1, (width, height), result['requested_crop'], tools, deadline)
        self.assertEqual(result['original_render_sha256'], hashlib.sha256(original).hexdigest())
        source, changed = Image.open(io.BytesIO(original)), Image.open(io.BytesIO(derived))
        allowed = Image.new('L', source.size, 0)
        draw = ImageDraw.Draw(allowed)
        cx, cy = rendering['crop_pixels'][:2]
        for mask in result['derivation']['masks']:
            left, top, right, bottom = mask['pixels']
            bbox = self.native['words'][mask['native_word']]['bbox']
            self.assertEqual(mask['source_bbox'], bbox)
            self.assertTrue(left * .36 >= bbox[0] and top * .36 >= bbox[1])
            self.assertTrue(right * .36 <= bbox[2] and bottom * .36 <= bbox[3])
            draw.rectangle((left-cx, top-cy, right-cx-1, bottom-cy-1), fill=255)
        difference = ImageChops.difference(source.convert('RGB'), changed.convert('RGB'))
        difference.paste((0, 0, 0), mask=allowed)
        self.assertIsNone(difference.getbbox())

    def test_nonzero_crop_offset_keeps_masks_and_ocr_in_original_page_coordinates(self):
        captured = []
        original = subprocess.Popen
        def launch(command, *args, **kwargs):
            if command[0].endswith('/tesseract') and command[-1] == 'tsv':captured.append(Path(command[1]).read_bytes())
            return original(command, *args, **kwargs)
        with patch('rebuild.native.adapter.subprocess.Popen', side_effect=launch):
            result = ocr_uncovered(self.raw, 1, self.native, self.refs, (50, 150, 550, 680))
        self.assertEqual(result['requested_crop'], [50., 150., 550., 680.])
        self.assertTrue(all(value > 0 for value in result['rendering']['crop_pixels'][:2]))
        self.assertTrue(any('RECLASSIFICAR' in word['text'] for word in result['words']))
        self.assertNotIn('FIRST', [word['text'] for word in result['words']])
        self.verify_pixels(result, captured[0])

    def test_unmasked_native_overlap_remains_explicit_pending_reference(self):
        word = self.native['words'][0]
        crop = (60, word['bbox'][1]-15, 420, word['bbox'][3]+15)
        result = ocr_uncovered(self.raw, 1, self.native, [], crop)
        self.assertEqual(result['derivation']['masks'], [])
        self.assertTrue(result['overlap_word_refs'])
        self.assertTrue(any(0 in row['native_words'] for row in result['overlap_word_refs']))
        self.assertIn({'code': 'ocr_native_overlap_pending'}, result['issues'])

    def test_foreign_context_reference_and_crop_bounds_fail_closed(self):
        for refs in ([True], [0, 0], [999], list(range(257))):
            with self.subTest(refs=refs[:3]), self.assertRaises(NativeExtractionError):
                ocr_uncovered(self.raw, 1, self.native, refs, self.crop)
        for field, value in [('document_sha256', '0'*64), ('page', 2), ('width', 600)]:
            native = copy.deepcopy(self.native);native[field] = value
            with self.subTest(field=field), self.assertRaises(NativeExtractionError):
                ocr_uncovered(self.raw, 1, native, self.refs, self.crop)
        for crop in (None, (-1, 0, 30, 30), (1, 1, 1, 2), (0, 0, float('nan'), 1)):
            with self.subTest(crop=crop), self.assertRaises(NativeExtractionError):
                ocr_uncovered(self.raw, 1, self.native, self.refs, crop)

    def test_oversized_output_and_engine_failure_are_boundaries(self):
        original = subprocess.Popen
        for response, reason in ((b'x' * (2*1024*1024+1), 'output limit'), (None, 'tool rejected')):
            def launch(command, *args, **kwargs):
                if command[0].endswith('/tesseract') and command[-1] == 'tsv':
                    code = ('import sys;sys.stdout.buffer.write(b"x"*' + str(len(response)) + ')' if response is not None and len(response) > 1024
                            else 'import sys;sys.stdout.buffer.write(' + repr(response) + ')')
                    command = ['/bin/false'] if response is None else [sys.executable, '-c', code]
                return original(command, *args, **kwargs)
            with self.subTest(bytes=None if response is None else len(response)), patch('rebuild.native.adapter.subprocess.Popen', side_effect=launch), self.assertRaisesRegex(NativeExtractionError, reason):
                ocr_uncovered(self.raw, 1, self.native, self.refs, (50, 100, 540, 450))

    def test_good_oversized_good_retains_words_and_all_held_stays_unresolved(self):
        long = 'é' * 257
        original = subprocess.Popen
        for tokens in (['GOOD', long, 'KEPT'], [long]):
            rows = ['\t'.join(FIELDS)]
            for index, text in enumerate(tokens):
                rows.append(f'5\t1\t1\t1\t1\t{index+1}\t{10+50*index}\t10\t20\t10\t90\t{text}')
            response = ('\n'.join(rows) + '\n').encode()
            def launch(command, *args, **kwargs):
                if command[0].endswith('/tesseract') and command[-1] == 'tsv':
                    command = [sys.executable, '-c', 'import sys;sys.stdout.buffer.write(' + repr(response) + ')']
                return original(command, *args, **kwargs)
            with self.subTest(count=len(tokens)), patch('rebuild.native.adapter.subprocess.Popen', side_effect=launch):
                result = ocr_uncovered(self.raw, 1, self.native, self.refs, (50, 100, 540, 450))
            self.assertEqual([word['text'] for word in result['words']], ['GOOD', 'KEPT'] if len(tokens) == 3 else [])
            self.assertEqual([word['order'] for word in result['words']], [0, 1] if len(tokens) == 3 else [])
            self.assertEqual(result['word_source_orders'], [0, 2] if len(tokens) == 3 else [])
            self.assertEqual(result['state'], 'ocr_candidate' if len(tokens) == 3 else 'unresolved')
            held = result['pending_token_refs']
            self.assertEqual(len(held), 1)
            self.assertEqual((held[0]['source_order'], held[0]['text_bytes'], held[0]['text_sha256'], held[0]['reason']),
                             (1 if len(tokens) == 3 else 0, len(long.encode()), hashlib.sha256(long.encode()).hexdigest(), 'ocr_token_byte_budget'))
            self.assertNotIn('text', held[0])
            self.assertEqual(result['ocr_output_sha256'], hashlib.sha256(response).hexdigest())

    def test_actual_long_native_word_outside_crop_obeys_canonical_d2_bound(self):
        writer = PdfWriter()
        source = writer.add_page(PdfReader(io.BytesIO(self.raw)).pages[0])
        source.merge_page(PdfReader(io.BytesIO(long_native_fixture())).pages[0])
        output = io.BytesIO();writer.write(output);raw = output.getvalue()
        native = extract_page(raw, 1)
        long_words = [word for word in native['words'] if len(word['text']) == 5000]
        self.assertEqual(len(long_words), 1)
        self.assertLess(long_words[0]['bbox'][3], 100)
        context = {'content_digest': native['document_sha256'], 'page_count': native['page_count'],
                   'method_name': native['method']['name'], 'method_version': native['method']['version']}
        self.assertEqual(decide(native, context, 1)['state'], 'native_evidence')
        original_native = copy.deepcopy(native)
        result = ocr_uncovered(raw, 1, native, [], (50, 100, 540, 450))
        self.assertTrue(result['words'])
        self.assertEqual(native, original_native)

    def test_missing_tool_and_truncated_pdf_do_not_return_a_candidate(self):
        with patch('rebuild.native.ocr.shutil.which', return_value=None), self.assertRaises(NativeExtractionError):
            ocr_uncovered(self.raw, 1, self.native, self.refs, self.crop)
        with self.assertRaises(NativeExtractionError):
            ocr_uncovered(self.raw[:-100], 1, self.native, self.refs, self.crop)


if __name__ == '__main__':
    unittest.main()
