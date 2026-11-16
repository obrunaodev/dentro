"""Credential/configuration regressions; no database or Docker required."""
import os
from pathlib import Path
import tempfile
import unittest

import manage


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="dentro-b11-config-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name) / "private"
        manage.initialize(self.directory)

    def test_independent_private_credentials(self):
        passwords = []
        for side in manage.SIDES:
            manage.configuration(self.directory, side)
            for name in ("admin_password", "app_password"):
                passwords.append((self.directory / side / name).read_text())
        self.assertEqual(len(set(passwords)), 4)

    def test_reinitialization_never_overwrites(self):
        before = (self.directory / "vps" / "app_password").read_bytes()
        with self.assertRaises(FileExistsError):
            manage.initialize(self.directory)
        self.assertEqual((self.directory / "vps" / "app_password").read_bytes(), before)

    def test_missing_settings_rejected(self):
        config = self.directory / "vps" / "compose.env"
        for key in manage.CONFIG_KEYS:
            original = config.read_text()
            config.write_text("\n".join(row for row in original.splitlines() if not row.startswith(key + "=")))
            with self.assertRaisesRegex(ValueError, "exactly four"):
                manage.configuration(self.directory, "vps")
            config.write_text(original)

    def test_cross_side_secret_reference_rejected(self):
        config = self.directory / "vps" / "compose.env"
        config.write_text(config.read_text().replace("vps/app_password", "iaia/app_password"))
        with self.assertRaisesRegex(ValueError, "belong to this"):
            manage.configuration(self.directory, "vps")

    def test_public_permissions_rejected(self):
        os.chmod(self.directory / "vps" / "app_password", 0o644)
        with self.assertRaisesRegex(ValueError, "0600"):
            manage.configuration(self.directory, "vps")

    def test_identical_admin_and_app_secret_rejected(self):
        target = self.directory / "vps"
        (target / "app_password").write_bytes((target / "admin_password").read_bytes())
        with self.assertRaisesRegex(ValueError, "must differ"):
            manage.configuration(self.directory, "vps")

    def test_invalid_project_identity_rejected(self):
        with self.assertRaisesRegex(ValueError, "Instance"):
            manage.compose_command(self.directory, "vps", "../existing")

    def test_nonportable_secret_paths_rejected_before_creation(self):
        for suffix in ("with space", "with$(shell)", "with\"quote"):
            path = Path(self.temporary.name) / suffix
            with self.assertRaisesRegex(ValueError, "path requires"):
                manage.initialize(path)
            self.assertFalse(path.exists())

    def test_other_host_config_not_required(self):
        (self.directory / "iaia" / "compose.env").unlink()
        self.assertTrue(manage.configuration(self.directory, "vps").is_file())


if __name__ == "__main__":
    unittest.main()
