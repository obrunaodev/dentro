import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from backend.collectors.documents import read_document
from backend.collectors.public_session import request_public, _tokens
from tests.collector_config import register_source
from tests.test_cms_journal import signed_content


class PublicSessionTest(unittest.TestCase):
    def setUp(self):
        _tokens.clear()
        self.source = register_source('https://publisher.org.br/search', allowed_hosts=['publisher.org.br', 'files.org.br'],
            config={'public_session': {'url': 'https://publisher.org.br/anonymous-session', 'token_path': 'data.token'}})

    def test_public_session_is_reused_without_forwarding_token_to_download_host(self):
        calls = []

        def download(url, **kwargs):
            calls.append((url, kwargs))
            return b'{"data":{"token":"anonymous-test-token"}}' if url.endswith('/anonymous-session') else b'public body'

        request_public(self.source, self.source['url'], fetcher=download)
        request_public(self.source, self.source['url'], fetcher=download)
        request_public(self.source, 'https://files.org.br/file.pdf', fetcher=download)
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[1][1]['headers']['Authorization'], 'Bearer anonymous-test-token')
        self.assertNotIn('headers', calls[-1][1])
        self.assertEqual(calls[0][1]['data'], b'{}')

    def test_source_user_agent_is_limited_to_its_own_host(self):
        source = register_source('https://publisher.org.br/search', config={'request': {'user_agent': 'Browser/1.0'}})
        calls = []
        def download(url, **options):
            calls.append(options)
            return b'public content'
        request_public(source, source['url'], fetcher=download, headers={'Accept': 'application/pdf'})
        request_public(source, 'https://files.org.br/notice.pdf', fetcher=download)
        self.assertEqual(calls[0]['headers'], {'Accept': 'application/pdf', 'User-Agent': 'Browser/1.0'})
        self.assertNotIn('headers', calls[1])

    def test_source_user_agent_is_used_for_document_downloads(self):
        source = register_source('https://publisher.org.br', config={'request': {'user_agent': 'Browser/1.0'}})
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory}), \
                patch('backend.collectors.documents.fetch', return_value=b'<article>Public notice</article>') as download:
            read_document(source['id'], 'https://publisher.org.br/notice')
        self.assertEqual(download.call_args.kwargs['headers']['User-Agent'], 'Browser/1.0')

    def test_user_agent_cannot_inject_headers(self):
        for value in ('Browser\r\nAuthorization: secret', '', 42, 'x' * 513):
            with self.subTest(value=value), self.assertRaises(ValueError):
                register_source(config={'request': {'user_agent': value}})

    def test_expired_token_is_renewed_once_and_second_rejection_is_not_hidden(self):
        sessions, reads = [], []

        def download(url, **kwargs):
            if url.endswith('/anonymous-session'):
                sessions.append(url)
                return b'{"data":{"token":"public-token"}}'
            reads.append(url)
            raise HTTPError(url, 401, 'Unauthorized', {}, None)

        with self.assertRaises(HTTPError):
            request_public(self.source, self.source['url'], fetcher=download)
        self.assertEqual(len(sessions), 2)
        self.assertEqual(len(reads), 2)

    def test_unlisted_session_endpoint_and_malformed_tokens_are_rejected(self):
        self.source['config']['public_session']['url'] = 'https://another.org.br/session'
        with self.assertRaisesRegex(ValueError, 'allowlist'):
            request_public(self.source, 'https://another.org.br/file', fetcher=lambda *args, **kwargs: b'{}')
        self.source['config']['public_session']['url'] = 'https://publisher.org.br/anonymous-session'
        with self.assertRaisesRegex(ValueError, 'invalid session token'):
            request_public(self.source, self.source['url'], fetcher=lambda *args, **kwargs: b'{"data":{"token":"bad\\nvalue"}}')

    def test_json_embedded_pdf_keeps_original_response_and_extracts_real_pdf(self):
        source = register_source('https://publisher.org.br/file', config={
            'document': {'container': 'json_base64', 'base64_path': 'data.file'}})
        pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()
        body = json.dumps({'data': {'file': base64.b64encode(pdf).decode()}}).encode()
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.documents.fetch', return_value=body):
            document = read_document(source['id'], source['url'])
            self.assertEqual(document['content_format'], 'json_base64')
            self.assertEqual(document['status'], 'extracted')
            self.assertEqual(len(document['pages']), 2)
            self.assertEqual(Path(folder, document['original_archive_key']).read_bytes(), body)
            self.assertEqual(Path(folder, document['archive_key']).read_bytes(), pdf)

    def test_embedded_non_pdf_is_rejected_instead_of_treated_as_html(self):
        source = register_source('https://publisher.org.br/file', config={
            'document': {'container': 'json_base64', 'base64_path': 'data.file'}})
        body = b'{"data":{"file":"bm90IGEgcGRm"}}'
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.documents.fetch', return_value=body), self.assertRaises(ValueError):
            read_document(source['id'], source['url'])

    def test_json_can_carry_a_cms_wrapped_pdf_without_claiming_signature_validation(self):
        source = register_source('https://publisher.org.br/file', config={
            'document': {'container': 'json_base64', 'base64_path': 'data.file'}})
        pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()
        body = json.dumps({'data': {'file': base64.b64encode(signed_content(pdf)).decode()}}).encode()
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.documents.fetch', return_value=body):
            document = read_document(source['id'], source['url'])
        self.assertEqual(document['content_format'], 'json_base64_cms_signed_data_signature_unverified')
        self.assertEqual(document['status'], 'extracted')
