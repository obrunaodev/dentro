import base64
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.collectors.cms import DATA, SIGNED_DATA, encapsulated_pdf
from backend.collectors.documents import read_document
from tests.collector_config import register_source
from backend.collectors.sources import archive_response


def element(tag, body):
    size = len(body)
    length = bytes([size]) if size < 128 else b'\x84' + size.to_bytes(4, 'big')
    return bytes([tag]) + length + body


def signed_content(pdf):
    content = element(48, element(6, DATA) + element(160, element(4, pdf)))
    signed = element(48, element(2, b'\x01') + element(49, b'') + content + element(49, b''))
    return b'\x30\x80' + element(6, SIGNED_DATA) + element(160, signed) + b'\x00\x00'


class CmsJournalTest(unittest.TestCase):
    def test_cms_original_is_distinct_from_derived_pdf_without_signature_claim(self):
        pdf = b'%PDF-1.7\ncontent'
        original = signed_content(pdf)
        self.assertEqual(encapsulated_pdf(original), (pdf, 'cms_signed_data_signature_unverified'))
        self.assertEqual(encapsulated_pdf(pdf), (pdf, 'pdf'))

    def test_malformed_or_non_pdf_cms_is_rejected(self):
        for body in (b'', b'not CMS', signed_content(b'not PDF'), signed_content(b'%PDF-')[:-1], b'\x30\x80' * 30):
            with self.subTest(body=body[:20]), self.assertRaises(ValueError):
                encapsulated_pdf(body)

    @unittest.skipUnless(shutil.which('pdftotext') or importlib.util.find_spec('pypdf'), 'PDF extractor unavailable')
    def test_configured_container_attaches_matched_page_and_preserves_signed_original(self):
        pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()
        original = signed_content(pdf)
        url = 'https://publisher.org.br/signed/edition'
        definition = register_source(url, role='gazette', config={'document':{'container':'cms','page_field':'page','kind':'gazette_page'}})
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory}), patch('backend.collectors.documents.fetch', return_value=original):
            document = read_document(definition['id'], url, context={'page':2,'source_definition':definition})
            self.assertEqual(document['pages'][0]['page'], 2)
            self.assertIn('SECOND PAGE', document['pages'][0]['text'])
            self.assertNotIn('FIRST PAGE', document['pages'][0]['text'])
            self.assertEqual((Path(directory) / document['original_archive_key']).read_bytes(), original)
            self.assertEqual((Path(directory) / document['archive_key']).read_bytes(), pdf)
            self.assertEqual(document['content_format'], 'cms_signed_data_signature_unverified')


if __name__ == '__main__':
    unittest.main()
