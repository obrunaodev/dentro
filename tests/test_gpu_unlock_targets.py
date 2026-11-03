import unittest
import json
from pathlib import Path
import tempfile
from unittest.mock import call, patch

from tools.gpu_unlock_persistent import render_settings, render_target_settings
from tools.gpu_unlock_targets import _update_grub, extend_targets, validate_second_baseline


class GPUUnlockTargetExpansionTest(unittest.TestCase):
    def test_explicit_pair_preserves_existing_gpu_and_boot_settings(self):
        targets = extend_targets(['0000:01:00.0'], '0000:06:00.0')
        config = render_target_settings(targets)
        self.assertIn('gpu_unlock.targets=0000:01:00.0,0000:06:00.0', config)
        self.assertIn('GRUB_TIMEOUT=5', config)
        self.assertNotIn('targets=all', config)
        self.assertEqual(render_target_settings(['0000:01:00.0']), render_settings('0000:01:00.0'))

    def test_duplicates_wildcards_and_already_expanded_lists_are_rejected(self):
        for current, additional in ((['0000:01:00.0'], '0000:01:00.0'),
                                    (['0000:01:00.0'], 'all'),
                                    (['0000:01:00.0'], '0000:06:00.0;reboot'),
                                    (['0000:01:00.0', '0000:06:00.0'], '0000:07:00.0'), ([], '0000:06:00.0')):
            with self.subTest(current=current, additional=additional), self.assertRaises(ValueError):
                extend_targets(current, additional)

    def test_at_most_two_explicit_targets_are_allowed(self):
        for targets in ([], ['0000:01:00.0', '0000:06:00.0', '0000:07:00.0'], 'all'):
            with self.subTest(targets=targets), self.assertRaises(ValueError):
                render_target_settings(targets)

    def test_gpu0_baseline_cannot_authorize_gpu1(self):
        with self.assertRaises(ValueError):
            validate_second_baseline({'correctness_passed': True, 'pci_bus_id': '0000:01:00.0'}, '0000:06:00.0')
        with self.assertRaises(ValueError):
            validate_second_baseline({'correctness_passed': False, 'pci_bus_id': '0000:06:00.0'}, '0000:06:00.0')
        validate_second_baseline({'correctness_passed': True, 'pci_bus_id': '0000:06:00.0'}, '0000:06:00.0')


class GPUUnlockTargetFileTest(unittest.TestCase):
    def test_target_update_preserves_boot_image_record_and_original_gpu(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            grub = directory / 'targets.cfg'
            grub.write_text(render_settings('0000:01:00.0'))
            receipt = {'target': '0000:01:00.0', 'files': {str(grub): 'old', '/boot/fixture.img': 'unchanged'}}
            with patch('tools.gpu_unlock_targets.GRUB', grub), patch('tools.gpu_unlock_targets.subprocess.run') as command:
                _update_grub(directory, receipt, ['0000:01:00.0', '0000:06:00.0'])
            saved = json.loads((directory / 'persistent-install.json').read_text())
            self.assertEqual(saved['target'], '0000:01:00.0')
            self.assertEqual(saved['files']['/boot/fixture.img'], 'unchanged')
            self.assertEqual(saved['targets'], ['0000:01:00.0', '0000:06:00.0'])
            self.assertEqual(command.call_args_list, [call(['update-grub'], check=True),
                                                     call(['grub-script-check', '/boot/grub/grub.cfg'], check=True)])

    def test_pending_change_does_not_replace_current_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            grub = directory / 'targets.cfg'
            original = render_settings('0000:01:00.0')
            grub.write_text(original)
            grub.with_suffix('.cfg.pending').write_text('pending')
            with patch('tools.gpu_unlock_targets.GRUB', grub), self.assertRaises(FileExistsError):
                _update_grub(directory, {'files': {}}, ['0000:01:00.0', '0000:06:00.0'])
            self.assertEqual(grub.read_text(), original)


if __name__ == '__main__':
    unittest.main()
