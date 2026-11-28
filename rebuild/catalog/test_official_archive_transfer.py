"""Exercise signed original transfer, stored-byte integrity and a disabled publisher."""

import asyncio
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

from rebuild.catalog.official_archive import _original, _REQUEST, _RESULT, receive
from rebuild.accounts import private_transport, upload_capability
from rebuild.evidence.storage import StorageError
from rebuild.delivery.contract import ContractError, digest


@contextmanager
def server(handler):
    with ThreadingHTTPServer(('127.0.0.1',0),handler) as httpd:
        worker = Thread(target=httpd.serve_forever, kwargs={'poll_interval':0.01})
        worker.start()
        try:
            yield f'http://127.0.0.1:{httpd.server_port}'
        finally:
            httpd.shutdown()
            worker.join()


async def body(response):
    try:
        return b''.join([chunk async for chunk in response.body_iterator])
    finally:
        await response.background()


class ArchiveTransferTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.keys = {}
        for name in ('official-page-request','official-page-response'):
            key = os.urandom(32)
            self.keys[name] = lambda key=key: (1,key)
            (self.work/(name+'.json')).write_text(json.dumps({'epoch':1,'key':key.hex()}))
        self.raw = b'<!DOCTYPE html><html><body>Original oficial</body></html>'
        self.checksum = sha256(self.raw).hexdigest()
        self.document = {'source_url':'https://publisher-is-offline.invalid/edital',
                         'digest':self.checksum, 'size':len(self.raw)}
        self.query = {'contest':str(uuid4()), 'revision':1, 'act':'a'*64, 'digest':self.checksum,
                      'locator':digest(self.document['source_url']), 'attachment':'', 'version':'', 'page':1}

    def test_only_content_addressed_store_is_read_and_corrupt_bytes_fail_before_response(self):
        seen, payload = [], [self.raw]
        class Store(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                self.send_response(200)
                self.send_header('Content-Length',str(len(payload[0])))
                self.end_headers()
                self.wfile.write(payload[0])
            def log_message(self, *args):
                pass
        key = self.work/'store.json'
        key.write_text(json.dumps({'accessKey':'a'*24,'secretKey':'b'*64}))
        key.chmod(0o600)
        with server(Store) as endpoint, patch.dict(os.environ, S3_PUBLIC_CREDENTIAL_FILE=str(key),
                S3_PUBLIC_ENDPOINT=endpoint, S3_PUBLIC_BUCKET='evidence'):
            file = _original(self.document, lambda form, checksum:{'X-Expected-Format':form})
            self.assertEqual(file.headers['x-expected-format'],'html')
            self.assertEqual(asyncio.run(body(file)),self.raw)
            payload[0] = b'x'*len(self.raw)
            with self.assertRaises(StorageError):
                _original(self.document, lambda *args:{})
        self.assertEqual(seen,[f'/evidence/sha256/{self.checksum}']*2)

    def test_browser_gets_a_download_only_after_the_signed_bytes_match(self):
        keys, passed, checksum = self.keys, [], self.checksum
        payload, original, binding = [self.raw], self.raw, ['direct']
        class Peer(BaseHTTPRequestHandler):
            def do_POST(self):
                request = self.rfile.read(int(self.headers['Content-Length']))
                passed.append(private_transport.verify(self.path,request,_REQUEST,keys['official-page-request']))
                proof = private_transport.sign(self.path, {'format':'html','sha256':checksum,'binding':binding[0]}, _RESULT,
                                               keys['official-page-response'], request=request)
                self.send_response(200)
                self.send_header('Content-Type','application/octet-stream')
                self.send_header('Content-Length',str(len(payload[0])))
                self.send_header('X-Dentro-Document',proof.decode('ascii'))
                self.end_headers()
                self.wfile.write(payload[0])
            def log_message(self, *args):
                pass
        with server(Peer) as endpoint, patch.dict(os.environ, APP_MODE='local', PRIVATE_TRANSFER_PEER=endpoint,
                                                   PRIVATE_TRANSFER_CREDENTIAL_DIR=str(self.work)):
            response = receive('original', self.query)
            self.assertEqual(response.media_type,'application/octet-stream')
            self.assertTrue(response.headers['Content-Disposition'].startswith('attachment;'))
            self.assertEqual(response.headers['X-Content-Type-Options'],'nosniff')
            self.assertEqual(asyncio.run(body(response)),original)
            bundle_query = self.query | {'digest':'b'*64, 'version':checksum}
            with self.assertRaises(ContractError):
                receive('original', bundle_query)
            binding[0] = 'gazette_article'
            self.assertEqual(asyncio.run(body(receive('original',bundle_query))),original)
            with self.assertRaises(ContractError):
                receive('original',bundle_query | {'version':'c'*64})
            binding[0] = 'direct'
            payload[0] = b'x'*len(original)
            with self.assertRaises(upload_capability.AuthorityUnavailable):
                receive('original', self.query)
        self.assertEqual(passed,[self.query,bundle_query,bundle_query,bundle_query | {'version':'c'*64},self.query])
