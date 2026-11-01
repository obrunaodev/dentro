import hashlib
import gzip
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.pdf_refresh import EXTRACTION_VERSION, refresh_pdf_text
from app.pdf_text import ExtractionError


class ArchivedPDFRefreshTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = patch.dict(os.environ, {'DENTRO_DATA_DIR': folder.name})
        environment.start(); self.addCleanup(environment.stop)
        body = (Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/mg_two_pages.pdf').read_bytes()
        self.digest = hashlib.sha256(body).hexdigest()
        self.original = self.folder / 'source-archive' / 'fixture' / self.digest
        self.original.parent.mkdir(parents=True); self.original.write_bytes(body)
        self.document = {'id': 'official', 'archive_key': 'fixture/' + self.digest, 'kind': 'gazette_edition',
                         'status': 'needs_ocr', 'pages': []}

    def test_upgraded_text_is_cached_without_changing_the_original(self):
        result = refresh_pdf_text(self.document, extract=True)
        self.assertEqual([page['page'] for page in result['pages']], [1, 2])
        self.assertEqual(hashlib.sha256(self.original.read_bytes()).hexdigest(), self.digest)
        self.original.rename(self.original.with_name('offline'))
        cached = refresh_pdf_text(self.document)
        self.assertEqual(result, cached)

    def test_isolated_acts_and_selected_pages_never_expand_into_the_whole_diary(self):
        isolated = {**self.document, 'act_isolated': True}
        self.assertEqual(refresh_pdf_text(isolated, extract=True), isolated)
        page = {**self.document, 'kind': 'gazette_page', 'pages': [{'page': 2, 'text': 'Old page text'}]}
        result = refresh_pdf_text(page, extract=True)
        self.assertEqual([item['page'] for item in result['pages']], [2])

    def test_corrupted_archive_cannot_be_used_as_evidence(self):
        self.original.write_bytes(b'%PDF replaced')
        with self.assertRaises(ExtractionError):
            refresh_pdf_text(self.document, extract=True)

    def test_official_html_documents_keep_their_existing_extraction(self):
        document = {**self.document, 'media_type': 'text/html; charset=utf-8',
                    'pages': [{'page': 1, 'text': 'Official institution page'}]}
        self.original.write_text('<html>Official institution page</html>')
        self.assertEqual(refresh_pdf_text(document, extract=True), document)

    def test_unlinked_or_traversing_archive_paths_are_not_opened(self):
        for key in ('../private/file', '/etc/passwd', None):
            document = {**self.document, 'archive_key': key}
            self.assertEqual(refresh_pdf_text(document, extract=True), document)

    def test_partial_layout_enrichment_preserves_other_readable_native_pages(self):
        original = {**self.document, 'status': 'extracted', 'pages': [
            {'page': 1, 'text': 'Native salary table'}, {'page': 2, 'text': 'Readable native deadline'}]}
        cache = self.folder / 'pdf-text-cache' / f'{self.digest}-v{EXTRACTION_VERSION}.json.gz'
        cache.parent.mkdir()
        cache.write_bytes(gzip.compress(json.dumps({'status': 'extracted_partial', 'pages': [
            {'page': 1, 'text': 'Structured salary table', 'extraction_method': 'docling'}]}).encode()))
        result = refresh_pdf_text(original)
        self.assertEqual([page['page'] for page in result['pages']], [1, 2])
        self.assertEqual(result['pages'][0]['text'], 'Structured salary table')
        self.assertEqual(result['pages'][1]['text'], 'Readable native deadline')
        self.assertEqual(result['status'], 'extracted_partial')
