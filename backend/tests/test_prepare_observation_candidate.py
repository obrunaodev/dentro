"""Exercise cold-copy checkpoint and inventory guards without PostgreSQL."""
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {'ST16_COPY_DEADLINE':str(time.time()+300)}):
    from tools import prepare_observation_candidate as clone
from tools import verify_observation_clone as verify


class ColdCloneTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.source = root / 'source'
        self.task = root / 'task'
        self.source.mkdir(); self.task.mkdir()
        (self.source / 'base').mkdir()
        (self.source / 'base' / 'row').write_bytes(b'original\x00bytes')
        self.target = self.task / 'working'
        self.manifest = self.task / 'clone-manifest.jsonl'
        self.stack = patch.multiple(clone, SOURCE=self.source, ROOT=self.task, TARGET=self.target,
            MANIFEST=self.manifest, DEADLINE=time.time()+300)
        self.stack.start(); self.addCleanup(self.stack.stop)
        self.environment = patch.dict(os.environ, {'ST16_COLD_SOURCE':'7703332848834527266'})
        self.environment.start(); self.addCleanup(self.environment.stop)
        self.verifier = patch.multiple(verify, SOURCE=self.source, TARGET=self.target, MANIFEST=self.manifest)
        self.verifier.start(); self.addCleanup(self.verifier.stop)

    def test_copy_inventory_and_changed_target_detection(self):
        clone.main()
        verify.main()
        self.assertEqual((self.target / 'base' / 'row').read_bytes(), b'original\x00bytes')
        (self.target / 'base' / 'row').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'target no longer matches'):
            clone.main()

    def test_source_link_is_rejected(self):
        (self.source / 'link').symlink_to(self.source / 'base' / 'row')
        with self.assertRaisesRegex(ValueError, 'unsupported links'):
            clone.main()
        self.assertFalse(self.manifest.exists())

    def test_unrecorded_partial_is_not_overwritten(self):
        (self.target / 'base').mkdir(parents=True)
        partial = self.target / 'base' / 'row.st16-partial'
        partial.write_bytes(b'preserved')
        with self.assertRaisesRegex(ValueError, 'Unrecorded partial'):
            clone.main()
        self.assertEqual(partial.read_bytes(), b'preserved')


if __name__ == '__main__':
    unittest.main()
