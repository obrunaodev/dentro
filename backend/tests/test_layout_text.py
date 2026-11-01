import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pypdf import PdfWriter
from app.layout_text import extract_layout_pdf


@unittest.skipUnless(importlib.util.find_spec('docling') and os.environ.get('DOCLING_ARTIFACTS_PATH'),
                     'Dedicated Docling image and models required')
class LayoutExtractionTest(unittest.TestCase):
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
