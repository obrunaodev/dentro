"""Drive the quarantine GET client against exact and malformed loopback 404s."""
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
import uuid
from xml.etree import ElementTree

from rebuild.accounts import upload_quarantine as quarantine
from rebuild.accounts.upload_staging import Stage

A, B = sorted(quarantine.BUCKETS)
PIN = Stage('f43-quarantine/' + 'd' * 32, 451, 'c' * 64)
CREDENTIAL = {'accessKey': 'a' * 24, 'secretKey': 'b' * 64}
TARGET = f'/{A}/{PIN.key}'
REQUEST_ID = '000102030405060708091011'


def _error(**changes):
    fields = {'Code': 'NoSuchKey', 'Message': 'The specified key does not exist.', 'Resource': TARGET,
              'RequestId': REQUEST_ID, 'Key': PIN.key, 'BucketName': A}
    fields.update(changes)
    xml = ElementTree.Element('Error')
    for name, value in fields.items():
        ElementTree.SubElement(xml, name).text = value
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ElementTree.tostring(xml, encoding='utf-8')


def _headers(body, **changes):
    fields = {'Content-Type': 'application/xml', 'Content-Length': str(len(body)), 'X-Amz-Request-Id': REQUEST_ID}
    fields.update(changes)
    return [f'{name}: {value}'.encode('ascii') for name, value in fields.items() if value is not None]


@contextmanager
def _serve(body, headers, *, delay=0):
    observed = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            observed.append((self.path, self.headers.get('Authorization', '').startswith('AWS4-HMAC-SHA256 ')))
            self.close_connection = True
            with suppress(OSError):
                self.wfile.write(b'\r\n'.join([b'HTTP/1.1 404 Not Found', b'Connection: close', *headers, b'', b'']))
                if delay:
                    for byte in body:
                        self.wfile.write(bytes((byte,)))
                        time.sleep(delay)
                else:
                    self.wfile.write(body)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        try:
            yield server.server_port, observed
        finally:
            server.shutdown()
            thread.join(1)


class UploadAbsenceTests(unittest.TestCase):
    def setUp(self):
        self.spool = Path(self.enterContext(TemporaryDirectory(prefix='f44a-absence-')))
        self.scopes = {str(uuid.uuid4()): (A, CREDENTIAL), str(uuid.uuid4()): (
            B, {'accessKey': 'e' * 24, 'secretKey': 'f' * 64})}

    def _read(self, port, deadline):
        gateway = quarantine.FixtureQuarantine(self.scopes, self.spool, '127.0.0.1', 1, None, None, s3_port=port)
        gateway._store_and_verify((A, CREDENTIAL), PIN, False, None, deadline)

    def _reject(self, body, headers, *, delay=0, timeout=2):
        with _serve(body, headers, delay=delay) as (port, observed):
            start = time.monotonic()
            with self.assertRaises(quarantine.QuarantineError) as result:
                self._read(port, start + timeout)
            elapsed = time.monotonic() - start
            self.assertEqual(observed, [(TARGET, True)])
        self.assertIs(type(result.exception), quarantine.QuarantineError)
        self.assertIsNone(result.exception.__cause__)
        for secret in (PIN.key, PIN.checksum, *CREDENTIAL.values()):
            self.assertNotIn(secret, str(result.exception))
        return elapsed

    def test_only_framed_exact_no_such_key_is_absent(self):
        body = _error()
        with _serve(body, _headers(body)) as (port, observed):
            with self.assertRaises(quarantine.QuarantineAbsent):
                self._read(port, time.monotonic() + 2)
            self.assertEqual(observed, [(TARGET, True)])

    def test_rejects_bucket_or_scope_mismatch_and_unexpected_xml(self):
        valid = _error()
        variants = {
            'missing bucket': _error(Code='NoSuchBucket'),
            'other owner resource': _error(Resource=f'/{B}/{PIN.key}'),
            'different resource in same owner': _error(Resource=f'/{A}/opaque-other'),
            'other owner bucket': _error(BucketName=B),
            'other key': _error(Key='opaque-other'),
            'other request id': _error(RequestId='unbound'),
            'generic XML': valid.partition(b'<Error>')[0] + b'<Error><Code>NoSuchKey</Code></Error>',
            'malformed': valid[:-3],
            'non-UTF8 bytes': valid.replace(b'The specified', b'\xffspecified'),
            'unexpected declaration': valid.replace(b'UTF-8', b'ISO-8859-1'),
            'BOM': b'\xef\xbb\xbf' + valid,
            'BOM before root': valid.replace(b'<Error>', b'\xef\xbb\xbf<Error>'),
            'extra XML field': _error(Unexpected='extra'),
            'duplicate XML field': valid.replace(b'</Error>', b'<Code>NoSuchKey</Code></Error>'),
            'nested field': valid.replace(b'<Code>', b'<Code><Nested/>'),
            'extension': valid.replace(b'<Error>', b'<!DOCTYPE Error><Error>'),
            'attributes': valid.replace(b'<Error>', b'<Error variant="alternate">'),
        }
        for name, body in variants.items():
            with self.subTest(case=name):
                self._reject(body, _headers(body))

    def test_rejects_ambiguous_headers_and_truncated_framing(self):
        valid = _error()
        valid_headers = _headers(valid)
        for metadata in ({'Content-Type': 'text/plain'}, {'Content-Type': None}, {'Content-Length': None},
                         {'Content-Length': '0' + str(len(valid))}, {'Content-Length': '4097'},
                         {'Content-Length': 'not-a-length'}, {'Content-Encoding': 'identity'},
                         {'Transfer-Encoding': 'chunked'}, {'Content-Range': 'bytes 0-1/2'},
                         {'Trailer': 'X-Amz-Request-Id'}, {'X-Amz-Request-Id': None}):
            with self.subTest(metadata=metadata):
                self._reject(valid, _headers(valid, **metadata))
        for header in (b'Content-Length: 1', b'Content-Type: application/xml',
                       b'X-Amz-Request-Id: conflicting', b'invalid header without delimiter'):
            with self.subTest(header=header):
                self._reject(valid, valid_headers + [header])
        self._reject(valid[:-9], valid_headers)
        text = b'not found'
        self._reject(text, _headers(text, **{'Content-Type': 'text/plain'}))

    def test_trickled_valid_absence_cannot_outlast_shared_deadline(self):
        valid = _error()
        elapsed = self._reject(valid, _headers(valid), delay=0.02, timeout=0.25)
        self.assertGreaterEqual(elapsed, 0.2)
        self.assertLess(elapsed, 1)


if __name__ == '__main__':
    unittest.main()
