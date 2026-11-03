import hashlib
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from tools.gpu_unlock_snapshot import archive_configs, verify_manifest


class UnlockSnapshotTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_archive_preserves_symlinks_and_private_permissions(self):
        source = self.root / 'boot'
        source.mkdir()
        (source / 'initrd-stock').write_bytes(b'original boot image')
        (source / 'initrd').symlink_to('initrd-stock')
        destination = self.root / 'backup.tar.gz'
        archive_configs([source], destination)
        with tarfile.open(destination) as archive:
            member = archive.getmember(str(source / 'initrd').lstrip('/'))
            self.assertTrue(member.issym())
            self.assertEqual(member.linkname, 'initrd-stock')
        self.assertEqual(destination.stat().st_mode & 0o777, 0o600)

    def test_existing_backup_is_never_overwritten(self):
        destination = self.root / 'backup.tar.gz'
        destination.write_bytes(b'preserved backup')
        with self.assertRaises(ValueError):
            archive_configs([], destination)
        self.assertEqual(destination.read_bytes(), b'preserved backup')

    def test_checksum_verification_rejects_modified_recovery_files(self):
        path = self.root / 'runtime.json'
        path.write_bytes(b'original')
        (self.root / 'manifest.json').write_text(json.dumps({'sha256': {'runtime.json': hashlib.sha256(b'original').hexdigest()}}))
        self.assertIn('runtime.json', verify_manifest(self.root)['sha256'])
        path.write_bytes(b'modified')
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            verify_manifest(self.root)

    def test_manifest_cannot_select_a_file_outside_the_snapshot(self):
        (self.root / 'manifest.json').write_text(json.dumps({'sha256': {'../outside': 'a' * 64}}))
        with self.assertRaisesRegex(ValueError, 'Invalid snapshot member'):
            verify_manifest(self.root)


if __name__ == '__main__':
    unittest.main()
