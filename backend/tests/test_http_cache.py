import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from collectors.http_cache import revalidated_get, read_http_body


class Response(io.BytesIO):
    def __init__(self, body, headers):
        super().__init__(body)
        self.status, self.headers = 200, headers

    def geturl(self):
        return 'https://publisher.example/document.pdf'


class Publisher:
    def __init__(self):
        self.body, self.etag, self.requests = b'%PDF-original\n%%EOF', '"one"', []
        self.fail, self.headers = False, {}

    def open(self, request, timeout):
        self.requests.append(request)
        if self.fail:
            raise HTTPError(request.full_url, 503, 'Unavailable', {}, None)
        if request.get_header('If-none-match') == self.etag:
            raise HTTPError(request.full_url, 304, 'Unchanged', {}, None)
        return Response(self.body, {'ETag': self.etag, **self.headers})


class RevalidationTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.environment = patch.dict(os.environ, {'DENTRO_DATA_DIR': self.folder.name, 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.publisher = Publisher()

    def fetch(self, headers=None):
        return revalidated_get(self.publisher, Request('https://publisher.example/document.pdf', headers=headers or {}), 10, 10000)

    def test_unchanged_response_reuses_verified_bytes_and_changed_url_content_is_replaced(self):
        original = self.fetch()
        cached = self.fetch()
        self.assertEqual(cached, original)
        self.assertEqual(cached.http_evidence['status'], 304)
        self.publisher.body, self.publisher.etag = b'%PDF-amendment\n%%EOF', '"two"'
        revised = self.fetch()
        self.assertEqual(revised, b'%PDF-amendment\n%%EOF')
        self.assertNotEqual(original.http_evidence['sha256'], revised.http_evidence['sha256'])

    def test_daily_full_check_detects_change_even_when_publisher_keeps_incorrect_etag(self):
        self.fetch()
        self.publisher.body = b'%PDF-replaced-without-new-etag\n%%EOF'
        record_path = next((Path(self.folder.name) / 'http-cache').glob('*.json'))
        record = json.loads(record_path.read_text())
        record['full_checked_at'] = 0
        record_path.write_text(json.dumps(record))
        self.assertEqual(self.fetch(), self.publisher.body)
        self.assertFalse(self.publisher.requests[-1].has_header('If-none-match'))

    def test_corrupted_archive_forces_full_fetch_and_origin_failure_never_serves_stale_data(self):
        first = self.fetch()
        archive = Path(self.folder.name) / 'source-archive/http' / first.http_evidence['sha256']
        archive.unlink()
        self.assertEqual(self.fetch(), first)
        self.assertFalse(self.publisher.requests[-1].has_header('If-none-match'))
        self.publisher.fail = True
        with self.assertRaises(HTTPError):
            self.fetch()

    def test_authenticated_and_no_store_responses_are_not_cached(self):
        self.fetch({'Authorization': 'Bearer private'})
        self.assertFalse((Path(self.folder.name) / 'http-cache').exists())
        self.publisher.headers = {'Cache-Control': 'no-store'}
        self.fetch()
        self.assertFalse((Path(self.folder.name) / 'http-cache').exists())


class CompleteResponseTest(unittest.TestCase):
    def test_truncated_content_length_is_not_accepted(self):
        with self.assertRaisesRegex(URLError, 'Incomplete HTTP response'):
            read_http_body(Response(b'short', {'Content-Length': '100'}), 1000)

    def test_unsolicited_partial_response_is_not_accepted(self):
        response = Response(b'partial', {'Content-Range': 'bytes 0-6/100'})
        with self.assertRaisesRegex(URLError, 'partial HTTP'):
            read_http_body(response, 1000)

    def test_incomplete_pdf_without_length_is_not_accepted(self):
        with self.assertRaisesRegex(URLError, 'end marker'):
            read_http_body(Response(b'%PDF-1.7\ntruncated', {}), 1000)

    def test_complete_pdf_can_have_trailing_whitespace(self):
        body = b'%PDF-1.7\nfixture\n%%EOF\n  '
        self.assertEqual(read_http_body(Response(body, {'Content-Length': str(len(body))}), 1000), body)

    def test_oversized_response_is_rejected_before_reading(self):
        response = Response(b'body', {'Content-Length': '10001'})
        with self.assertRaisesRegex(ValueError, 'download limit'):
            read_http_body(response, 1000)
        self.assertEqual(response.tell(), 0)
