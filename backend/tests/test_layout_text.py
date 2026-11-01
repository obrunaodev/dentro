import importlib.util
import json
import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

from pypdf import PdfWriter
from app.layout_text import extract_layout_pdf


class LayoutConfigurationTest(unittest.TestCase):
    def test_markdown_furniture_is_preserved_without_relaxing_numeric_checks(self):
        from app.layout_engine import _export_pages
        from app.document_quality import page_quality
        class Document:
            def export_to_dict(self):
                return {'pages': {'1': {}}, 'tables': [], 'texts': [
                    {'label': 'page_footer', 'text': 'Página 1 de 12 · Edição 85/2026', 'prov': [{'page_no': 1}]}]}
            def export_to_markdown(self, page_no):
                return 'Cargo de analista com remuneração mensal de 5000 reais.'
        page = _export_pages(Document(), 1, 1)[0]
        native = {'page': 1, 'text': page['text']}
        self.assertIn('85/2026', page['text'])
        self.assertTrue(page_quality(page, 'layout', native)['accepted'])
        changed = {**page, 'text': page['text'].replace('5000', '500')}
        self.assertEqual(page_quality(changed, 'layout', native)['reason'], 'numeric_evidence_missing')

    def test_busy_dedicated_gpu_defers_without_loading_cpu_models(self):
        from app.layout_engine import _admission
        from runtime.gpu_lock import GPUBusy, gpu_lease
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,
                {'DENTRO_LAYOUT_PHYSICAL_GPU': '0', 'DENTRO_GPU_LOCK_DIR': folder,
                 'DENTRO_GPU_WAIT_SECONDS': '1', 'DENTRO_LAYOUT_BUSY_POLICY': 'defer'}):
            with gpu_lease(folder), self.assertRaises(GPUBusy):
                with _admission('cuda:0'):
                    self.fail('Busy GPU must not admit CPU fallback')
            self.assertEqual(list(Path(folder).glob('*.ticket')), [])

    def test_invalid_page_ranges_and_devices_fail_before_loading_models(self):
        from app.layout_engine import convert_pages
        for start, end in ((0, 1), (2, 1), (1, 17)):
            with self.assertRaisesRegex(ValueError, 'batch'):
                convert_pages('unopened.pdf', start, end)
        with patch.dict(os.environ, {'DENTRO_LAYOUT_DEVICE': 'automatic'}), self.assertRaisesRegex(ValueError, 'device'):
            convert_pages('unopened.pdf', 1, 1)


@unittest.skipUnless(importlib.util.find_spec('docling') and os.environ.get('DOCLING_ARTIFACTS_PATH'),
                     'Dedicated Docling image and models required')
class LayoutExtractionTest(unittest.TestCase):
    def test_real_table_diagnostics_do_not_corrupt_subprocess_json(self):
        from app.pdf_text import _bounded_output
        fixture = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/emater_2026_base.pdf'
        raw = _bounded_output([sys.executable, '-m', 'app.layout_text', str(fixture), '3', '4'], timeout=240)
        pages = json.loads(raw)
        self.assertEqual([page['page'] for page in pages], [3, 4])
        self.assertTrue(any(page['layout']['tables'] for page in pages))

    def test_persistent_cpu_reuses_models_without_losing_page_evidence(self):
        from app.layout_engine import _converter, convert_pages
        fixture = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/mg_two_pages.pdf'
        with patch.dict(os.environ, {'DENTRO_LAYOUT_DEVICE': 'cpu'}):
            first = convert_pages(str(fixture), 1, 1)
            hits = _converter.cache_info().hits
            second = convert_pages(str(fixture), 1, 1)
        self.assertGreater(_converter.cache_info().hits, hits)
        self.assertEqual(first, second)
        self.assertEqual(first[0]['layout']['device'], 'cpu')

    def test_busy_gpu_uses_cpu_without_entering_another_consumers_lease(self):
        from app.layout_engine import convert_pages
        from runtime.gpu_lock import gpu_lease
        fixture = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/mg_two_pages.pdf'
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,
                {'DENTRO_LAYOUT_DEVICE': 'cuda:0', 'DENTRO_LAYOUT_PHYSICAL_GPU': '0',
                 'DENTRO_GPU_LOCK_DIR': folder}), gpu_lease(folder):
            pages = convert_pages(str(fixture), 1, 1)
            self.assertEqual(len(list(Path(folder).glob('*.ticket'))), 1)
        self.assertEqual(pages[0]['layout']['device'], 'cpu')

    def test_layout_batches_preserve_page_coordinates_and_resume_after_restart(self):
        fixture = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/mg_two_pages.pdf'
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_DATA_DIR': folder}):
            writer = PdfWriter()
            writer.append(str(fixture))
            writer.append(str(fixture), pages=(0, 1))
            path = Path(folder) / 'three-pages.pdf'
            with path.open('wb') as stream:
                writer.write(stream)
            status, first = extract_layout_pdf(str(path))
            self.assertEqual(status, 'extracted_partial')
            self.assertEqual([page['page'] for page in first], [1, 2])
            status, second = extract_layout_pdf(str(path))
            self.assertEqual(status, 'extracted')
            self.assertEqual([page['page'] for page in second], [1, 2, 3])
            self.assertEqual(first[0], second[0])
            self.assertTrue(all(page['extraction_method'] == 'docling' for page in second))
            self.assertTrue(all(page['layout']['page']['size']['width'] > 0 for page in second))
            self.assertTrue(any(block.get('prov') for page in second for block in page['layout']['blocks']))
            self.assertEqual(extract_layout_pdf(str(path)), (status, second))
