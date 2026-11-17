"""Actual CPU Poppler regressions for deterministic page candidates and bounds."""
import hashlib
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from rebuild.native.adapter import extract_page, inspect_document, NativeExtractionError, MAX_PDF_BYTES, _run, _words, NS

FIXTURES = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors'


class NativeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.raw = (FIXTURES / 'mg_two_pages.pdf').read_bytes()

    def test_actual_two_pages_requested_in_reverse_order_are_deterministic(self):
        second, first = extract_page(self.raw, 2), extract_page(self.raw, 1)
        self.assertEqual(second, extract_page(self.raw, 2))
        self.assertEqual((first['page'], second['page'], first['page_count']), (1, 2, 2))
        self.assertEqual(first['document_sha256'], hashlib.sha256(self.raw).hexdigest())
        self.assertEqual(first['method']['name'], 'poppler-bbox-layout')
        self.assertRegex(first['method']['version'], r'^\d+\.\d+\.\d+$')
        self.assertEqual((first['width'], first['height']), (595.2756, 841.8898))
        self.assertEqual([word['text'] for word in first['words']],
                         ['FIRST', 'PAGE:', 'ANALISTA', 'TECNOLOGIA', 'DA', 'INFORMACAO'])
        self.assertEqual([word['order'] for word in first['words']], list(range(6)))
        self.assertEqual(first['words'][0]['bbox'], [72.0, 133.2738, 106.668, 144.3738])
        self.assertEqual(second['words'][0]['text'], 'SECOND')
        self.assertEqual(first['state'], 'native_candidate')
        self.assertNotIn('accepted', first)

    def test_metadata_inspection_binds_page_enumeration_to_exact_body_and_tool(self):
        metadata = inspect_document(self.raw)
        self.assertEqual(metadata['document_sha256'], hashlib.sha256(self.raw).hexdigest())
        self.assertEqual(metadata['page_count'], 2)
        self.assertEqual(metadata['method'], extract_page(self.raw, 2)['method'])
        self.assertEqual(set(metadata), {'document_sha256', 'page_count', 'method'})

    def test_actual_scan_returns_unresolved_native_empty_candidate(self):
        result = extract_page((FIXTURES / 'scanned_official_act.pdf').read_bytes(), 1)
        self.assertEqual(result['words'], [])
        self.assertEqual(result['state'], 'unresolved')
        self.assertEqual(result['issues'], [{'code': 'native_text_empty'}])
        self.assertNotIn('accepted', result)

    def test_invalid_inputs_page_bounds_and_malformed_or_truncated_pdf(self):
        for page in (0, -1, 3, 2001, True, '1', None):
            with self.subTest(page=page), self.assertRaises(NativeExtractionError):
                extract_page(self.raw, page)
        for raw in (None, b'', 'pdf', b'x' * (MAX_PDF_BYTES + 1), self.raw[:-40],
                    b'%PDF-1.7\nnot a PDF\n%%EOF'):
            with self.subTest(raw_type=type(raw).__name__), self.assertRaises(NativeExtractionError):
                extract_page(raw, 1)

    def test_missing_tool_is_an_explicit_boundary_failure(self):
        with patch('rebuild.native.adapter.shutil.which', return_value=None):
            with self.assertRaisesRegex(NativeExtractionError, 'Installed Poppler'):
                extract_page(self.raw, 1)

    def test_real_child_output_and_timeout_bounds(self):
        with self.assertRaisesRegex(NativeExtractionError, 'output limit'):
            _run([sys.executable, '-c', 'import sys;sys.stdout.write("x"*100000)'], time.monotonic() + 3, 1000)
        started = time.monotonic()
        with self.assertRaisesRegex(NativeExtractionError, 'deadline'):
            _run([sys.executable, '-c', 'import time;time.sleep(3)'], time.monotonic() + .05, 1000)
        self.assertLess(time.monotonic() - started, 2)

    def test_cancelled_tool_that_cannot_be_reaped_is_a_typed_failure(self):
        launch = subprocess.Popen
        children = []

        def delayed_reap(*args, **kwargs):
            child = launch(*args, **kwargs)
            wait = child.wait
            children.append((child, wait))

            def expire(timeout=None):
                if timeout == 1:
                    raise subprocess.TimeoutExpired(child.args, timeout)
                return wait(timeout=timeout)

            child.wait = expire
            return child

        try:
            with patch('rebuild.native.adapter.subprocess.Popen', side_effect=delayed_reap):
                with self.assertRaisesRegex(NativeExtractionError, 'cleanup exceeded') as raised:
                    _run([sys.executable, '-c', 'import time;time.sleep(3)'], time.monotonic() + .05, 1000)
            self.assertIsInstance(raised.exception.__cause__, subprocess.TimeoutExpired)
            child, _ = children[0]
            self.assertTrue(child.stdout.closed and child.stderr.closed)
        finally:
            for child, wait in children:
                wait(timeout=5)

    def test_malformed_native_output_and_coordinate_bounds(self):
        for raw in (b'<bad', b'<html/>', f'<html xmlns="{NS[1:-1]}"><page width="NaN" height="10"/></html>'.encode(),
                    b'<!ENTITY unsafe "x"><html/>'):
            with self.subTest(raw=raw), self.assertRaises(NativeExtractionError):
                _words(raw)


if __name__ == '__main__':
    unittest.main()
