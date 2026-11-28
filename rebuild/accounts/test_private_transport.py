"""Verify the upload-only signed lifetime against the machine body budget."""
import secrets
import unittest
from unittest.mock import patch

from rebuild.accounts import private_transport as transport
from rebuild.accounts.store import Denied


class UploadTransportTest(unittest.TestCase):
    def test_slow_upload_remains_valid_at_use_and_other_assertions_expire(self):
        key, rotated = secrets.token_bytes(32), secrets.token_bytes(32)
        upload = transport.PDF_UPLOAD_PATH
        download = '/transfer/v1/private-pdf/download'
        body, schema = {'value': 'fixture'}, {'value': ('enum', 'fixture')}
        load = lambda: (1, key)
        with patch.object(transport.protocol, '_now', return_value=100):
            signed_upload = transport.sign(upload, body, schema, load)
            upload_reply = transport.sign(upload, body, schema, load, request=signed_upload)
            signed_download = transport.sign(download, body, schema, load)
        with patch.object(transport.protocol, '_now', return_value=100 + transport.PDF_BODY_TIMEOUT):
            self.assertEqual(transport.verify(upload, signed_upload, schema, load), body)
            with self.assertRaises(Denied):
                transport.verify(upload, signed_upload, schema, lambda: (2, rotated))
            with self.assertRaises(Denied):
                transport.verify(upload, upload_reply, schema, load, request=signed_upload)
            with self.assertRaises(Denied):
                transport.verify(download, signed_download, schema, load)
        with patch.object(transport.protocol, '_now', return_value=100 + transport.PDF_UPLOAD_TIMEOUT):
            with self.assertRaises(Denied):
                transport.verify(upload, signed_upload, schema, load)
