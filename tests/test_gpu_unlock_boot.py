import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch

from tools.gpu_unlock_boot import ENTRY_ID, _verify_test_image, render_entry, validate_boot_selection


class UnlockBootEntryTest(unittest.TestCase):
    def setUp(self):
        self.kernel = '6.12.10-fixture-generic'
        self.uuid = '11111111-2222-3333-4444-555555555555'
        self.cmdline = 'BOOT_IMAGE=/boot/vmlinuz-fixture root=UUID=' + self.uuid + ' ro quiet splash'
        self.image = '/boot/initrd.img-' + self.kernel + '-dentro-gpu-unlock-test'

    def test_entry_targets_one_function_and_uses_only_the_separate_initramfs(self):
        entry = render_entry(self.kernel, self.uuid, self.cmdline, '0000:01:00.0', self.image)
        self.assertIn('gpu_unlock.targets=0000:01:00.0', entry)
        self.assertIn('root=UUID=' + self.uuid + ' ro quiet splash', entry)
        self.assertIn('initrd ' + self.image, entry)
        self.assertNotIn('BOOT_IMAGE=', entry)
        self.assertNotIn('gpu_unlock.targets=all', entry)
        self.assertIn('panic=30', entry)

    def test_cannot_target_all_or_two_gpus_or_inject_grub_commands(self):
        for target in ('all', '0000:01:00.0,0000:06:00.0', '0000:01:00.0;reboot'):
            with self.assertRaises(ValueError):
                render_entry(self.kernel, self.uuid, self.cmdline, target, self.image)

    def test_existing_unlock_or_wrong_root_or_stock_initramfs_are_rejected(self):
        for cmdline, image in ((self.cmdline + ' gpu_unlock.targets=all', self.image),
                               ('root=/dev/other ro', self.image),
                               (self.cmdline, '/boot/initrd.img-' + self.kernel)):
            with self.assertRaises(ValueError):
                render_entry(self.kernel, self.uuid, cmdline, '0000:01:00.0', image)


class UnlockBootSelectionTest(unittest.TestCase):
    def test_consumed_empty_selection_allows_rollback(self):
        validate_boot_selection('next_entry=\n')

    def test_unset_and_own_trial_selection_are_allowed(self):
        for environment in ('', 'saved_entry=0\n', 'next_entry=' + ENTRY_ID + '\n'):
            with self.subTest(environment=environment):
                validate_boot_selection(environment)

    def test_other_or_ambiguous_selection_is_preserved(self):
        for environment in ('next_entry=another-kernel\n', 'next_entry=\nnext_entry=' + ENTRY_ID + '\n'):
            with self.subTest(environment=environment), self.assertRaisesRegex(RuntimeError, 'must not be overwritten'):
                validate_boot_selection(environment)


class UnlockInitramfsTest(unittest.TestCase):
    def test_dkms_module_is_accepted_and_late_unlock_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            main = run / 'verified-test-initramfs/main'
            order = main / 'scripts/init-top/ORDER'
            order.parent.mkdir(parents=True)
            order.write_text('/scripts/init-top/00-dentro-gpu-unlock "$@"\n/scripts/init-top/udev "$@"\n')
            module = main / 'lib/modules/fixture/updates/dkms/gpu_unlock.ko.zst'
            module.parent.mkdir(parents=True)
            module.write_bytes(b'fixture')
            firmware = main / 'lib/firmware/gpu-unlock/fixture.bin'
            firmware.parent.mkdir(parents=True)
            firmware.write_bytes(b'fixture')
            with patch('tools.gpu_unlock_boot.subprocess.run') as unpack:
                _verify_test_image(run, run / 'fixture.img', ['gpu-unlock/fixture.bin'])
                unpack.assert_called_once()
                order.write_text('/scripts/init-top/udev "$@"\n/scripts/init-top/00-dentro-gpu-unlock "$@"\n')
                with self.assertRaisesRegex(RuntimeError, 'before udev'):
                    _verify_test_image(run, run / 'fixture.img', ['gpu-unlock/fixture.bin'])


if __name__ == '__main__':
    unittest.main()
