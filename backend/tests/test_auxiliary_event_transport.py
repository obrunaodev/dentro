"""Verify the smaller reviewed shell/script cap at real parent/child and HTTP I/O boundaries."""
import os
import tempfile
import unittest
from unittest.mock import patch

from collectors.deadline_fetch import fetch as bounded_fetch
from collectors.sources import AUXILIARY_LIMIT, LIMIT, PDF_LIMIT, fetch
from test_http_cache import Response


class Publisher:
    def __init__(self):
        self.body = b'public application script'

    def open(self, request, timeout):
        response = Response(self.body, {'Cache-Control': 'no-store'})
        response.geturl = lambda: request.full_url
        return response


class AuxiliaryTransportLimitTest(unittest.TestCase):
    def test_actual_child_accepts_only_supported_limit_before_rejecting_private_destination(self):
        for limit in (AUXILIARY_LIMIT, LIMIT, PDF_LIMIT):
            with self.subTest(limit=limit), self.assertRaisesRegex(ValueError, 'not public HTTPS'):
                bounded_fetch('https://127.0.0.1/', timeout=5, limit=limit)
        with self.assertRaisesRegex(ValueError, 'bounded HTTP request'):
            bounded_fetch('https://127.0.0.1/', timeout=5, limit=AUXILIARY_LIMIT + 1)

    def test_http_body_cannot_exceed_two_mib_before_archive_or_interpretation(self):
        publisher = Publisher()
        publisher.body = b'public application script'
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'DENTRO_DATA_DIR': directory, 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'}), patch(
                'collectors.sources.build_opener', return_value=publisher):
            body = fetch('https://publisher.example.org/document.pdf', headers={'Accept': 'application/javascript'},
                         limit=AUXILIARY_LIMIT)
            self.assertEqual(body, publisher.body)
            publisher.body = b'x' * (AUXILIARY_LIMIT + 1)
            with self.assertRaisesRegex(ValueError, 'exceeded the download limit'):
                fetch('https://publisher.example.org/document.pdf', headers={'Accept': 'application/javascript'},
                      limit=AUXILIARY_LIMIT)


if __name__ == '__main__':
    unittest.main()
