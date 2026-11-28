"""Validate D1 operator configuration without replacing pure storage decisions."""
import json
from pathlib import Path
import tempfile
import unittest

from rebuild.evidence.storage import PublicStorage


class StorageConfigurationTests(unittest.TestCase):
    def test_operator_endpoint_bucket_and_credentials_are_explicit(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'public.json'
            path.write_text(json.dumps({'accessKey': 'a'*24, 'secretKey': 'b'*64}))
            path.chmod(0o600)
            client = PublicStorage(path, endpoint='http://s3:8333', bucket='d1-public-fixture')
            self.assertEqual(client.bucket, 'd1-public-fixture')
            with self.assertRaises(AttributeError):
                client.bucket = 'other'
            for endpoint in ('ftp://s3:8333', 'http://user:secret@s3:8333', 'http://s3:8333/path',
                             'http://s3:8333?x=1', 'http://s3:0', 'http://s3:8333\nHeader: value'):
                with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                    PublicStorage(path, endpoint=endpoint, bucket='d1-public-fixture')
            for bucket in ('', '../private', 'private/owner', 'Uppercase', 'x'*64):
                with self.subTest(bucket=bucket), self.assertRaises(ValueError):
                    PublicStorage(path, endpoint='http://s3:8333', bucket=bucket)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                PublicStorage(path, endpoint='http://s3:8333', bucket='d1-public-fixture')


if __name__ == '__main__':
    unittest.main()
