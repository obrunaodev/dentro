from hashlib import sha256
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

SCRIPT = Path(__file__).with_name('backup_live_files.sh')


class DigestCheck(unittest.TestCase):
    """verify_digest_names against a copied tree, without docker or rsync."""

    def setUp(self):
        self.folder = TemporaryDirectory()
        self.run_dir = Path(self.folder.name)
        self.listed = []

    def tearDown(self):
        self.folder.cleanup()

    def copied(self, folder, content, name=None):
        name = name or sha256(content).hexdigest()
        path = self.run_dir / 'files' / folder.strip('/') / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.listed.append(f'/{folder.strip("/")}/{name}')

    def check(self):
        (self.run_dir / 'transferred.txt').write_text(''.join(f'{p}\n' for p in self.listed))
        (self.run_dir / 'digest-errors.txt').write_text('')
        env = dict(os.environ, BACKUP_LIVE_FILES_NO_MAIN='1', BACKUP_ROOT=str(self.run_dir))
        done = subprocess.run(['sh', '-c', f'. "$1"; RUN_DIR="$2"; verify_digest_names', 'check',
                               str(SCRIPT), str(self.run_dir)], env=env, capture_output=True, text=True)
        mismatched = (self.run_dir / 'digest-mismatch.txt').read_text().splitlines()
        return done.returncode, done.stdout, mismatched

    def test_a_damaged_content_addressed_copy_fails(self):
        self.copied('home/x/evidence/bodies', b'original')
        self.copied('home/x/evidence/bodies', b'damaged', name=sha256(b'original').hexdigest()[::-1])
        status, out, mismatched = self.check()
        self.assertNotEqual(status, 0)
        self.assertIn('checked: 2, mismatched: 1', out)
        self.assertEqual(len(mismatched), 1)

    def test_key_named_caches_are_not_checked(self):
        self.copied('home/x/evidence/bodies', b'original')
        key = sha256(b'https://example.test/calendar').hexdigest()
        for cache in ('.edition-screen', '.dom-es-shared', '.sp-doe-shared'):
            self.copied(f'home/x/evidence/bodies/{cache}', b'["2026-11-29", "abc", {}]', name=key)
        status, out, mismatched = self.check()
        self.assertEqual((status, mismatched), (0, []), out)
        self.assertIn('checked: 1, mismatched: 0', out)

    def test_other_hidden_folders_are_still_checked(self):
        self.copied('home/x/evidence/.retained', b'damaged', name=sha256(b'original').hexdigest())
        status, _, mismatched = self.check()
        self.assertNotEqual(status, 0)
        self.assertEqual(len(mismatched), 1)

    def test_only_cache_files_checks_nothing_and_passes(self):
        self.copied('home/x/evidence/.edition-screen', b'receipt', name=sha256(b'key').hexdigest())
        status, out, mismatched = self.check()
        self.assertEqual((status, mismatched), (0, []), out)
        self.assertIn('checked: 0, mismatched: 0', out)


if __name__ == '__main__':
    unittest.main()
