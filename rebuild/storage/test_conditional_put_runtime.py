"""Qualify conditional S3 writes and exact 404s on the isolated F4.4 candidate."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPConnection, HTTPResponse
from io import BytesIO
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import socket
from threading import Barrier
import time
import unittest
import uuid
from xml.etree import ElementTree

from rebuild.evidence.spool import transfer_deadline
from rebuild.storage import verify

BUCKET, ABSENT_BUCKET = 'f44-private-existing', 'f44-private-absent'
LIMIT = 4096


def _pdf(title):
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.add_metadata({'/Title': title})
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()


def _target(bucket):
    return f'/{bucket}/f44-quarantine/{uuid.uuid4().hex}'


@contextmanager
def _conditional_put(target, body, credential, deadline, *, expect_continue=False):
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    extras = {'content-length': str(len(body)), 'content-type': 'application/pdf', 'if-none-match': '*'}
    if expect_continue:
        extras['expect'] = '100-continue'
    headers = verify.signature('PUT', target, '', body, credential, stamp, extras)
    connection = HTTPConnection(verify.HOST, timeout=5)
    try:
        with transfer_deadline(connection, deadline) as remember_socket:
            connection.connect()
            remember_socket()
            connection.putrequest('PUT', target, skip_host=True, skip_accept_encoding=True)
            for name, value in headers.items():
                connection.putheader(name, value)
            connection.endheaders()
            if expect_continue:
                # Use an unbuffered read so the final response remains on the original socket.
                with connection.sock.makefile('rb', buffering=0) as wire:
                    if (wire.readline(73), wire.readline(3)) != (b'HTTP/1.1 100 Continue\r\n', b'\r\n'):
                        raise AssertionError('The original signed request did not reach the body read')
            yield connection
    finally:
        connection.close()


def _finish(connection, body):
    connection.send(body)
    with connection.getresponse() as response:
        if len(response.read(LIMIT + 1)) > LIMIT:
            raise AssertionError('The conditional PUT response exceeded the fixture bound')
        return response.status


def _absence_code(reply, target):
    status, body, headers = reply
    fields = {name.lower(): value for name, value in headers.items()}
    if (status != 404 or not 0 < len(body) <= LIMIT or fields.get('content-type') != 'application/xml'
            or fields.get('content-length') != str(len(body))):
        return None
    try:
        xml = ElementTree.fromstring(body)
    except ElementTree.ParseError:
        return None
    if (xml.tag != 'Error' or len(xml) != 6 or {item.tag for item in xml} !=
            {'Code', 'Message', 'Resource', 'RequestId', 'Key', 'BucketName'}):
        return None
    _, bucket, key = target.split('/', 2)
    if (xml.findtext('Resource'), xml.findtext('BucketName'), xml.findtext('Key')) != (target, bucket, key):
        return None
    return xml.findtext('Code')


def _synthetic_404(body, mime, declared):
    incoming, outgoing = socket.socketpair()
    with incoming, outgoing:
        header = f'HTTP/1.1 404 Not Found\r\nContent-Type: {mime}\r\nContent-Length: {declared}\r\n\r\n'.encode()
        outgoing.sendall(header + body)
        outgoing.shutdown(socket.SHUT_WR)
        with HTTPResponse(incoming) as response:
            response.begin()
            return response.status, response.read(LIMIT + 1), dict(response.getheaders())


@unittest.skipUnless(os.environ.get('F44_STORAGE_RUNTIME') == '1', 'F4.4 isolated storage runtime required')
class ConditionalPutRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if IPv4Address(socket.gethostbyname('s3')) not in IPv4Network('10.233.192.128/28'):
            raise RuntimeError('F4.4 requires its isolated SeaweedFS client network')
        root = Path('/run/f44-identities')
        cls.owner, cls.absent = (json.loads((root / (name + '.json')).read_bytes()) for name in ('owner', 'missing'))
        cls.original = _pdf('F4.4 original')
        cls.takeover = _pdf('F4.4 takeover with distinguishable fixture SHA and length')

    def _put(self, target, body, deadline, gate=None):
        with _conditional_put(target, body, self.owner, deadline) as connection:
            if gate is not None:
                gate.wait(3)
            return _finish(connection, body)

    def _assert_winner(self, target, statuses):
        winners = [index for index, status in enumerate(statuses) if 200 <= status < 300]
        self.assertEqual(len(winners), 1, statuses)
        self.assertIn(statuses[1 - winners[0]], (409, 412), statuses)
        winner = (self.original, self.takeover)[winners[0]]
        status, body, _ = verify.request('GET', target, self.owner)
        self.assertEqual((status, len(body), sha256(body).digest()), (200, len(winner), sha256(winner).digest()))

    def test_concurrent_conditional_put_has_one_winner(self):
        for attempt in range(6):
            with self.subTest(attempt=attempt), ThreadPoolExecutor(max_workers=2) as pool:
                target, deadline, gate = _target(BUCKET), time.monotonic() + 7, Barrier(2)
                attempts = [pool.submit(self._put, target, body, deadline, gate) for body in (self.original, self.takeover)]
                self._assert_winner(target, [pending.result(timeout=8) for pending in attempts])

    def test_late_original_socket_cannot_overwrite_successful_takeover(self):
        for attempt in range(6):
            with self.subTest(attempt=attempt), ThreadPoolExecutor(max_workers=1) as pool:
                target, deadline = _target(BUCKET), time.monotonic() + 7
                with _conditional_put(target, self.original, self.owner, deadline, expect_continue=True) as original:
                    original.send(self.original[:31])
                    takeover = pool.submit(self._put, target, self.takeover, deadline).result(timeout=4)
                    delayed = _finish(original, self.original[31:])
                self.assertTrue(200 <= takeover < 300)
                self._assert_winner(target, (delayed, takeover))

    def test_signed_absence_distinguishes_bucket_and_rejects_inexact_404(self):
        target, absent_bucket = _target(BUCKET), _target(ABSENT_BUCKET)
        missing_key = verify.request('GET', target, self.owner)
        self.assertEqual(_absence_code(missing_key, target), 'NoSuchKey')
        self.assertEqual(_absence_code(verify.request('GET', absent_bucket, self.absent), absent_bucket), 'NoSuchBucket')
        self.assertIsNone(_absence_code(missing_key, _target(BUCKET)))
        xml = b'<Error><Code>NoSuchKey</Code></Error>'
        for raw, mime, size in ((b'not found', 'text/plain', 9), (xml, 'application/xml', len(xml)),
                                (missing_key[1][:-9], 'application/xml', len(missing_key[1]))):
            with self.subTest(mime=mime, length=size):
                self.assertIsNone(_absence_code(_synthetic_404(raw, mime, size), target))


if __name__ == '__main__':
    unittest.main()
