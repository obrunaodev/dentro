import unittest

from tools.gpu_unlock_persistent import render_settings, render_target_settings
from tools.gpu_unlock_targets import extend_targets, validate_second_baseline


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


if __name__ == '__main__':
    unittest.main()
