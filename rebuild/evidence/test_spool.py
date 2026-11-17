from hashlib import sha256
import http.client
from io import BytesIO
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch

from rebuild.evidence.spool import CHUNK_BYTES, MAX_PUBLIC_PDF_BYTES, ResponseLimit, spool_pdf
from rebuild.evidence.storage import PublicStorage
from rebuild.storage.verify import signature, signature_for_digest


class Response(BytesIO):
    length = None

    def __init__(self, data, *, advertised=None):
        super().__init__(data)
        self.advertised = advertised
        self.requests = []

    def getheader(self, name):
        return self.advertised if name == 'Content-Length' else None

    def read1(self, size):
        self.requests.append(size)
        return super().read1(size)


class PdfSpoolTests(unittest.TestCase):
    def test_full_8_mib_uses_finite_reads_and_replays_exact_signed_bytes(self):
        data = b'%PDF-' + b'x' * (MAX_PUBLIC_PDF_BYTES - 10) + b'%%EOF'
        stream = Response(data, advertised=str(len(data)))
        deadline = time.monotonic() + 10
        spool = spool_pdf(stream, deadline, MAX_PUBLIC_PDF_BYTES)
        self.addCleanup(spool.close)
        self.assertEqual((spool.size, spool.content_digest), (len(data), sha256(data).hexdigest()))
        replay = sha256()
        for chunk in spool.chunks(deadline):
            self.assertLessEqual(len(chunk), CHUNK_BYTES)
            replay.update(chunk)
        self.assertEqual(replay.hexdigest(), spool.content_digest)
        self.assertEqual(max(stream.requests), CHUNK_BYTES)
        stamp, credential = '20261117T000000Z', {'accessKey': 'fixture', 'secretKey': 'fixture-only'}
        self.assertEqual(signature_for_digest('PUT', '/x', '', spool.content_digest, credential, stamp),
                         signature('PUT', '/x', '', data, credential, stamp))

    def test_over_bound_lower_bound_and_content_length_are_distinguished(self):
        deadline = time.monotonic() + 10
        stream = Response(b'%PDF-abc')
        with self.assertRaises(ResponseLimit) as observed:
            spool_pdf(stream, deadline, 7)
        self.assertEqual((observed.exception.limit, observed.exception.observed, observed.exception.advertised), (7, 8, None))
        declared = Response(b'', advertised='100')
        with self.assertRaises(ResponseLimit) as advertised:
            spool_pdf(declared, deadline, 7)
        self.assertEqual((advertised.exception.observed, advertised.exception.advertised, declared.requests), (None, 100, []))

    def test_truncated_body_and_non_pdf_do_not_produce_a_spool(self):
        deadline = time.monotonic() + 10
        for stream, message in ((Response(b'%PDF-', advertised='7'), 'Incomplete'),
                                (Response(b'%PDF-1.7\n'), 'Complete PDF envelope'), (Response(b'<html>'), 'not a PDF')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                spool_pdf(stream, deadline, 10)

    def test_public_storage_cuts_off_trickled_headers_at_the_shared_deadline(self):
        self.check_trickle(False)

    def test_public_storage_cuts_off_body_after_http_10_detaches_the_socket(self):
        self.check_trickle(True)

    def check_trickle(self, body_first):
        incoming, outgoing = socket.socketpair()
        connection = http.client.HTTPConnection('local-fixture.invalid')
        connection.sock = incoming

        def trickle():
            try:
                outgoing.recv(8192)
                headers = b'HTTP/1.0 200 OK\r\nContent-Length: 10\r\n\r\n'
                if body_first:
                    outgoing.sendall(headers)
                for byte in (b'%PDF-%%EOF' if body_first else headers + b'%PDF-%%EOF'):
                    outgoing.sendall(bytes([byte]))
                    time.sleep(0.025)
            except OSError:
                pass

        peer = Thread(target=trickle)
        peer.start()
        try:
            with TemporaryDirectory() as directory:
                credential = Path(directory) / 'test-key.json'
                credential.write_text(json.dumps({'accessKey': 'a' * 24, 'secretKey': 'b' * 64}))
                credential.chmod(0o600)
                client = PublicStorage(credential, endpoint='http://local-fixture.invalid', bucket='test-bucket')
                with patch('rebuild.evidence.storage.http.client.HTTPConnection', return_value=connection):
                    start = time.monotonic()
                    with self.assertRaises(TimeoutError):
                        client.verify(sha256(b'%PDF-%%EOF').hexdigest(), 10, deadline=start + 0.075)
                    self.assertLess(time.monotonic() - start, 0.4)
                    if body_first:
                        self.assertIsNone(connection.sock)
        finally:
            incoming.close()
            outgoing.close()
            peer.join(1)
