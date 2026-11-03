import unittest

from tools.gpu_unlock_boot import render_entry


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


if __name__ == '__main__':
    unittest.main()
