"""Credential/configuration regressions; no database or Docker required."""
import os
from pathlib import Path
import tempfile
import subprocess
import unittest

from rebuild.infra import manage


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

    def test_entrypoint_stages_nonexecutable_bootstrap(self):
        root = Path(self.temporary.name)
        runtime = root / "runtime"
        initdb = root / "initdb"
        initdb.mkdir(mode=0o700)
        source = root / "bootstrap-source.sh"
        source.write_text("echo bootstrap-fixture\n")
        source.chmod(0o755)
        binaries = root / "bin"
        binaries.mkdir()
        # Ownership changes are a container-only I/O boundary.
        (binaries / "chown").write_text("#!/bin/sh\nexit 0\n")
        (binaries / "chown").chmod(0o755)
        official = root / "official.sh"
        official.write_text('#!/bin/sh\ntest "$APP_PASSWORD_FILE" = "$1"\n')
        official.chmod(0o755)
        script = Path(__file__).with_name("entrypoint.sh").read_text()
        for original, replacement in (("/run/dentro", str(runtime)),
                ("/run/secrets/app_password", str(self.directory / "vps" / "app_password")),
                ("/bootstrap-source.sh", str(source)),
                ("/docker-entrypoint-initdb.d", str(initdb)),
                ("/usr/local/bin/docker-entrypoint.sh", str(official))):
            script = script.replace(original, replacement)
        environment = dict(os.environ, PATH=f"{binaries}:{os.environ['PATH']}")
        subprocess.run(["sh", "-c", script, "entrypoint", str(runtime / "app_password")],
                       env=environment, check=True)
        staged = initdb / "10-bootstrap.sh"
        self.assertEqual(staged.read_bytes(), source.read_bytes())
        self.assertEqual(staged.stat().st_mode & 0o777, 0o644)
        self.assertEqual((runtime / "app_password").stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
