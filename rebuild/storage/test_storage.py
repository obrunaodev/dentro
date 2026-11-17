import json
from pathlib import Path
import stat
import tempfile
import tomllib
import unittest
from unittest.mock import patch

import setup
import verify


class CredentialTests(unittest.TestCase):
    def test_scopes_permissions_and_seal(self):
        with tempfile.TemporaryDirectory() as parent:
            directory = Path(parent) / "private"
            setup.initialize(directory)
            config = json.loads((directory / "s3.json").read_text())
            self.assertEqual(len(config["identities"]), 4)
            for identity in config["identities"][1:]:
                bucket = setup.BUCKETS[identity["name"]]
                self.assertEqual(identity["actions"], [f"{a}:{bucket}" for a in ["Read", "Write", "List"]])
            setup.seal(directory)
            config = json.loads((directory / "s3.json").read_text())
            self.assertEqual([i["name"] for i in config["identities"]], list(setup.BUCKETS))
            self.assertEqual(config["accounts"], [{"id": "bootstrap", "displayName": "B3.1 bucket creator"}])
            self.assertEqual(stat.S_IMODE((directory / "s3.json").stat().st_mode), 0o600)
            keys = [i["credentials"][0]["accessKey"] for i in config["identities"]]
            self.assertEqual(len(set(keys)), 3)
            with self.assertRaises(ValueError):
                setup.initialize(directory)

    def test_bad_credential_file_fails(self):
        with patch.object(Path, "read_text", return_value='{"accessKey": "a"}'):
            with self.assertRaises(ValueError):
                verify.identity("owner-a")


class RequestTests(unittest.TestCase):
    def test_fixture_capacity_covers_both_collections(self):
        root = Path(__file__).parent
        master = tomllib.loads((root / "master.toml").read_text())
        growth = master["master"]["volume_growth"]["copy_1"]
        self.assertEqual(growth, 1)
        compose = (root / "compose.yaml").read_text()
        self.assertIn("./master.toml:/etc/seaweedfs/master.toml:ro", compose)
        # Four volumes from the original failed allocation remain; two scopes still fit.
        self.assertIn("-volume.max=8", compose)
        self.assertLessEqual(4 + 2 * growth, 8)

    def test_signature_binds_method_path_body_and_secret(self):
        credential = {"accessKey": "synthetic-key", "secretKey": "synthetic-secret"}
        args = ("PUT", "/bucket/key", "", b"fixture", credential, "20261116T160000Z")
        signature = verify.signature(*args)["authorization"]
        for index, changed in [(0, "GET"), (1, "/bucket/other"), (3, b"other"),
                               (4, dict(credential, secretKey="wrong"))]:
            modified = list(args)
            modified[index] = changed
            self.assertNotEqual(signature, verify.signature(*modified)["authorization"])

    def test_explicit_signing_authority_keeps_the_existing_default(self):
        credential = {"accessKey": "synthetic-key", "secretKey": "synthetic-secret"}
        args = ("PUT", "/bucket/key", "", b"fixture", credential, "20261116T160000Z")
        self.assertEqual(verify.signature(*args), verify.signature(*args, authority=verify.HOST))
        alternate = verify.signature(*args, authority='new-s3:9000')
        self.assertEqual(alternate['host'], 'new-s3:9000')
        self.assertNotEqual(alternate['authorization'], verify.signature(*args)['authorization'])
        self.assertEqual(verify.HOST, 's3:8333')
        for authority in ('bad/route', 'user:secret@host', 'host\nHeader: bad', ''):
            with self.assertRaises(ValueError):
                verify.signature(*args, authority=authority)

    def test_denial_rejects_metadata_or_unexpected_status(self):
        for response in [(200, b"", {}), (403, b"<Error><Code>AccessDenied</Code><Contents>x</Contents></Error>", {}),
                         (403, b"<Error><Code>AccessDenied</Code></Error>", {"ETag": "secret"})]:
            with patch.object(verify, "request", return_value=response):
                with self.assertRaises(AssertionError):
                    verify.denied("synthetic", "GET", "/bucket/key")


if __name__ == "__main__":
    unittest.main()
