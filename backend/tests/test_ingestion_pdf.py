import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from app.ingestion_pdf import native_batch, run_page_process
from app.ingestion_page_packets import decode_page_packets
from app.pdf_text import ExtractionError


class BoundedNativeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'nine.pdf'
        fixture = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/mg_two_pages.pdf'
        reader, writer = PdfReader(fixture), PdfWriter()
        for _ in range(9):
            writer.add_page(reader.pages[0])
        with self.path.open('wb') as stream:
            writer.write(stream)

    def test_actual_cpu_extraction_is_limited_to_eight_pages_and_resumes(self):
        first = native_batch(str(self.path))
        self.assertEqual([page['page'] for page in first['pages']], list(range(1, 9)))
        self.assertEqual(first['next_page'], 9)
        self.assertFalse(first['complete'])
        last = native_batch(str(self.path), first=9)
        self.assertEqual([page['page'] for page in last['pages']], [9])
        self.assertIsNone(last['next_page'])
        self.assertTrue(all(page['extraction_method'] == 'native' for page in first['pages']))

    def test_preview_cannot_claim_full_processing_or_reject_later_roles(self):
        preview = native_batch(str(self.path), count=1, timeout=30, preview=True)
        self.assertEqual(len(preview['pages']), 1)
        self.assertEqual(preview['coverage'], 'preview')
        self.assertFalse(preview['complete'])
        self.assertEqual(preview['next_page'], 2)

    def test_hung_process_is_terminated_and_completed_pages_survive(self):
        header = json.dumps({'total_pages': 9, 'first_page': 1})
        page = json.dumps({'page': 1, 'text': 'Validated initial page', 'validation': {'accepted': True}})
        program = f'import os,time; print({header!r},flush=True); print({page!r},flush=True); time.sleep(60)'
        start = time.monotonic()
        result = run_page_process([sys.executable, '-c', program], .5)
        self.assertTrue(result['timed_out'])
        self.assertEqual(result['next_page'], 2)
        self.assertLess(time.monotonic() - start, 10.5)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'Process-group verification requires Linux procfs')
    def test_timeout_also_stops_the_owned_native_tool_child(self):
        child_file = self.path.parent / 'child-pid'
        header = json.dumps({'total_pages': 9, 'first_page': 1})
        program = ('import subprocess,sys,time; from pathlib import Path; '
            'child=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"]); '
            f'Path({str(child_file)!r}).write_text(str(child.pid)); print({header!r},flush=True); time.sleep(60)')
        result = run_page_process([sys.executable, '-c', program], 1)
        self.assertTrue(result['timed_out'])
        status = Path('/proc') / child_file.read_text() / 'stat'
        if status.exists():
            self.assertEqual(status.read_text().split()[2], 'Z')

    def test_invalid_pdf_and_out_of_order_page_packets_are_not_accepted(self):
        self.path.write_bytes(b'<html>Access denied</html>')
        with self.assertRaises(ExtractionError):
            native_batch(str(self.path))
        payload = json.dumps({'total_pages': 9, 'first_page': 1}) + '\n' + json.dumps({
            'page': 2, 'text': 'Wrong page number', 'validation': {'accepted': True}})
        with self.assertRaisesRegex(ExtractionError, 'out-of-order'):
            run_page_process([sys.executable, '-c', f'print({payload!r})'], 10)

    def test_batch_and_preview_limits_are_validated(self):
        for options in ({'count': 9}, {'count': True}, {'count': 2, 'preview': True}, {'timeout': 121},
                        {'count': 1, 'timeout': 31, 'preview': True}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                native_batch(str(self.path), **options)


class PagePacketTest(unittest.TestCase):
    def test_dependency_failure_remains_explicit_instead_of_looking_like_an_empty_pdf(self):
        raw = json.dumps({'error': {'code': 'cpu_dependency_unavailable', 'exception': 'ModuleNotFoundError'}}) + '\n'
        with self.assertRaisesRegex(ExtractionError, 'cpu_dependency_unavailable: ModuleNotFoundError'):
            decode_page_packets(raw, False)

    def test_completed_pages_survive_a_later_engine_failure(self):
        packets = [{'total_pages': 3, 'first_page': 1}, {'page': 1, 'text': 'Completed page'},
                   {'error': {'code': 'cpu_extraction_failed', 'exception': 'ExtractionError'}}]
        raw = ''.join(json.dumps(packet) + '\n' for packet in packets)
        self.assertEqual(decode_page_packets(raw, False), packets[:2])
        self.assertEqual(decode_page_packets(raw + '{"page":2', False), packets[:2])
        with self.assertRaisesRegex(ExtractionError, 'incomplete packet'):
            decode_page_packets(raw + '{"page":2', True)

    def test_real_cpu_entrypoint_emits_a_bounded_failure_without_a_private_path(self):
        import subprocess
        result = subprocess.run([sys.executable, '-m', 'app.ingestion_cpu', '/private/missing/document.pdf', 'native', '1', '1'],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        packet = json.loads(result.stdout)
        self.assertEqual(packet, {'error': {'code': 'cpu_file_or_model_unavailable', 'exception': 'FileNotFoundError'}})
        self.assertNotIn('/private/', result.stdout + result.stderr)
