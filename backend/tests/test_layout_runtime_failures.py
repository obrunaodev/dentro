"""Optional layout initialization failures retain page evidence and reach CPU OCR."""
import importlib.util
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from app.pdf_text import ExtractionError
import test_document_pipeline as pipeline


@unittest.skipUnless(importlib.util.find_spec('docling'),'Docling runtime required for initialization-boundary tests')
class LayoutRuntimeFailureTest(unittest.TestCase):
    def test_initialization_io_failures_are_extraction_errors_with_causes(self):
        from docling.document_converter import DocumentConverter
        from app.layout_engine import _converter
        _converter.cache_clear()
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'DOCLING_ARTIFACTS_PATH':folder}):
            for error in (RuntimeError('model initialization failed'),FileNotFoundError('model assets missing'),OSError('model read failed')):
                with self.subTest(error=type(error).__name__),patch.object(DocumentConverter,'initialize_pipeline',side_effect=error):
                    with self.assertRaisesRegex(ExtractionError,'Layout runtime initialization failed') as caught:
                        _converter('cpu')
                    self.assertIs(caught.exception.__cause__,error)
        self.assertEqual(_converter.cache_info().currsize,0)

    def test_gpu_capacity_deferral_does_not_become_a_failed_layout_page(self):
        from app.layout_engine import convert_pages
        from runtime.gpu_lock import GPUBusy,gpu_lease
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{
            'DENTRO_LAYOUT_DEVICE':'cuda:0','DENTRO_LAYOUT_PHYSICAL_GPU':'0',
            'DENTRO_GPU_LOCK_DIR':folder,'DENTRO_GPU_WAIT_SECONDS':'1','DENTRO_LAYOUT_BUSY_POLICY':'defer'}):
            with gpu_lease(folder),self.assertRaises(GPUBusy):
                convert_pages('unopened.pdf',1,1)


@unittest.skipUnless(importlib.util.find_spec('docling'),'Docling runtime required for initialization-boundary tests')
class LayoutFallbackRecoveryTest(unittest.TestCase):
    setUp=pipeline.ProgressiveDocumentTest.setUp
    register=pipeline.ProgressiveDocumentTest.register
    step=pipeline.ProgressiveDocumentTest.step

    def test_only_sparse_page_escalates_and_ocr_preserves_native_and_layout_failure(self):
        from docling.document_converter import DocumentConverter
        from app.layout_engine import _converter
        _converter.cache_clear()
        document=self.register('mg_two_pages.pdf')
        self.assertEqual(self.step()['unresolved_pages'],[1])
        with self.repo.connection() as db:
            originals=[dict(row) for row in db.execute("SELECT page,payload,validation FROM document_page_versions WHERE stage='native' ORDER BY page")]
        with patch.dict(os.environ,{'DENTRO_LAYOUT_DEVICE':'cpu'}), \
             patch.object(DocumentConverter,'initialize_pipeline',side_effect=RuntimeError('model unavailable')):
            self.assertEqual(self.step()['unresolved_pages'],[1])
        with self.repo.connection() as db:
            layout=[dict(row) for row in db.execute("SELECT page,payload,validation FROM document_page_versions WHERE stage='layout'")]
        self.assertEqual([row['page'] for row in layout],[1])
        self.assertEqual(json.loads(layout[0]['payload'])['stage_error'],'ExtractionError')
        self.assertIn('model unavailable',json.loads(layout[0]['payload'])['stage_detail'])
        self.assertFalse(json.loads(layout[0]['validation'])['accepted'])
        self.assertEqual(self.step()['status'],'extracted')
        with self.repo.connection() as db:
            self.assertEqual(originals,[dict(row) for row in db.execute("SELECT page,payload,validation FROM document_page_versions WHERE stage='native' ORDER BY page")])
            self.assertEqual([row[0] for row in db.execute("SELECT page FROM document_page_versions WHERE stage='ocr'")],[1])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind IN ('vision','document_vision')").fetchone()[0],0)
        self.assertTrue((self.root/'source-archive'/document['archive_key']).exists())
