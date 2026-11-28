import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import threading
import unittest
from unittest.mock import patch

import interrupt
import sigv4
import verify

CREDENTIAL = {"accessKey": "synthetic-test-key", "secretKey": "synthetic-test-secret"}


class BoundaryServer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_PUT(self):
        self.server.received = (dict(self.headers), self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(499)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if "?" in self.path:
            status, body = self.server.listing
        else:
            status, body = self.server.object
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        status, body = self.server.object
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()


class InterruptionTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), BoundaryServer)
        self.server.object = (404, b"<Error><Code>NoSuchKey</Code></Error>")
        self.server.listing = (200, b"<ListBucketResult/>")
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        host = f"127.0.0.1:{self.server.server_port}"
        # verify.request reads sigv4.HOST; interrupt.py also reads verify.HOST directly.
        for module in (sigv4, verify):
            endpoint = patch.object(module, "HOST", host)
            endpoint.start()
            self.addCleanup(endpoint.stop)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.worker.join)
        self.addCleanup(self.server.shutdown)

    def test_prefix_has_full_signed_length_and_digest_but_only_prefix_bytes(self):
        connection = interrupt.open_prefix("/bucket/key", CREDENTIAL, interrupt.BODY)
        connection.sock.shutdown(socket.SHUT_WR)
        self.assertEqual(connection.getresponse().status, 499)
        connection.close()
        headers, body = self.server.received
        self.assertEqual(headers["content-length"], str(len(interrupt.BODY)))
        self.assertEqual(headers["x-amz-content-sha256"], hashlib.sha256(interrupt.BODY).hexdigest())
        self.assertIn("SignedHeaders=content-length;host;", headers["authorization"])
        self.assertEqual(body, interrupt.BODY[:interrupt.PREFIX_BYTES])

    def test_absent_requires_authorized_listing_and_no_such_key(self):
        self.assertFalse(interrupt.snapshot("/bucket/key", CREDENTIAL, None)["listed"])
        self.server.object = (403, b"<Error><Code>AccessDenied</Code></Error>")
        with self.assertRaisesRegex(AssertionError, "incomplete object visible"):
            interrupt.snapshot("/bucket/key", CREDENTIAL, None)
        self.server.object = (404, b"<Error><Code>AccessDenied</Code></Error>")
        with self.assertRaisesRegex(AssertionError, "NoSuchKey"):
            interrupt.snapshot("/bucket/key", CREDENTIAL, None)
        self.server.listing = (403, b"<Error/>")
        with self.assertRaisesRegex(AssertionError, "LIST returned 403"):
            interrupt.snapshot("/bucket/key", CREDENTIAL, None)

    def test_complete_requires_exact_bytes_not_only_success_status(self):
        self.server.object = (200, b"partial")
        self.server.listing = (200, b"<ListBucketResult><Contents><Key>key</Key><Size>7</Size></Contents></ListBucketResult>")
        with self.assertRaisesRegex(AssertionError, "bytes, length or listing changed"):
            interrupt.snapshot("/bucket/key", CREDENTIAL, b"complete")
        with self.assertRaisesRegex(AssertionError, "incomplete object visible"):
            interrupt.snapshot("/bucket/key", CREDENTIAL, None)

    def test_prefix_bound_rejects_invalid_input(self):
        for body in ["not bytes", b"short", b"x" * 4097]:
            with self.assertRaises(ValueError):
                interrupt.open_prefix("/bucket/key", CREDENTIAL, body)


if __name__ == "__main__":
    unittest.main()
