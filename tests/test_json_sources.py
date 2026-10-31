import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.collectors.protocols import parse_json,field_at
from backend.collectors.sources import collect
from tests.collector_config import register_source


class JsonSourceTest(unittest.TestCase):
    def setUp(self):
        self.source=register_source('https://publications.org.br/api/editions',adapter='json',role='gazette',
            config={'items_path':'data','fields':{'title':'caption','url':'public_url','document_url':'pdf','published_at':'date','journal_id':'id'}})
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        env=patch.dict(os.environ,{'DENTRO_SOURCE_ARCHIVE':directory.name});env.start();self.addCleanup(env.stop)
        self.archive=Path(directory.name)

    def listing(self):
        return json.dumps({'data':[{'caption':'Official edition','public_url':'/edition/1','pdf':'/files/1.pdf','date':'2026-10-30','id':1}]}).encode()

    def test_configured_routes_preserve_public_and_download_identity(self):
        rows,_=parse_json(self.listing(),self.source,self.source['url'])
        self.assertEqual(rows[0]['url'],'https://publications.org.br/edition/1')
        self.assertEqual(rows[0]['document_url'],'https://publications.org.br/files/1.pdf')
        self.assertEqual(rows[0]['journal_id'],1)

    def test_document_fetch_uses_observed_download_route(self):
        pdf=b'%PDF-1.4\nfixture'
        with patch('backend.collectors.sources.fetch',return_value=self.listing()),patch('backend.collectors.documents.fetch',return_value=pdf) as fetch,patch('backend.collectors.documents.extract_pdf',return_value=('extracted',[{'page':1,'text':'Official publication'}])):
            result=collect(self.source['id'])
        self.assertEqual(fetch.call_args.args[0],'https://publications.org.br/files/1.pdf')
        self.assertEqual(result['observations'][0]['url'],'https://publications.org.br/edition/1')

    def test_unexpected_payload_is_not_empty_success(self):
        for body in (b'{}',b'{"data":{}}',b'not JSON'):
            with self.subTest(body=body),patch('backend.collectors.sources.fetch',return_value=body):
                self.assertEqual(collect(self.source['id'])['status'],'failed')

    def test_bad_pdf_keeps_original_archive_and_error(self):
        from backend.app.pdf_text import ExtractionError
        with patch('backend.collectors.sources.fetch',return_value=self.listing()),patch('backend.collectors.documents.fetch',return_value=b'%PDF-broken'),patch('backend.collectors.documents.extract_pdf',side_effect=ExtractionError('fixture')):
            result=collect(self.source['id'])
        document=result['observations'][0]['documents'][0]
        self.assertEqual(document['status'],'extraction_failed')
        self.assertEqual((self.archive/document['archive_key']).read_bytes(),b'%PDF-broken')

    def test_scanned_pdf_is_explicitly_pending_ocr(self):
        with patch('backend.collectors.sources.fetch',return_value=self.listing()),patch('backend.collectors.documents.fetch',return_value=b'%PDF-scan'),patch('backend.collectors.documents.extract_pdf',return_value=('needs_ocr',[])):
            result=collect(self.source['id'])
        self.assertEqual(result['observations'][0]['documents'][0]['status'],'needs_ocr')

    def test_individual_document_failure_does_not_erase_listing(self):
        with patch('backend.collectors.sources.fetch',return_value=self.listing()),patch('backend.collectors.documents.fetch',side_effect=ValueError('bad upstream format')):
            result=collect(self.source['id'])
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['observations'][0]['document_errors'][0]['error'],'ValueError')

    def test_literal_array_path_is_supported_without_expression_eval(self):
        self.assertEqual(field_at({'items':[{'title':'Literal'}]},'items.0.title'),'Literal')
        self.assertIsNone(field_at({'items':[]},'items.0.title'))
        with self.assertRaises(ValueError):
            field_at({},'items',required=True)

    def test_source_identity_is_not_required_to_parse_new_format(self):
        other=register_source('https://new-publisher.net/api',adapter='json',config=self.source['config'])
        rows,_=parse_json(self.listing(),other,other['url'])
        self.assertEqual(rows[0]['url'],'https://new-publisher.net/edition/1')
