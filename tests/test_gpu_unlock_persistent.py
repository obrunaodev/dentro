import unittest
import json
from pathlib import Path
import tempfile
import os
import subprocess

from tools.gpu_unlock_persistent import _record, render_hook, render_recovery, render_settings


class PersistentGPUSettingsTest(unittest.TestCase):
    def test_settings_preserve_existing_arguments_and_target_only_one_gpu(self):
        config = render_settings('0000:01:00.0')
        self.assertIn('$GRUB_CMDLINE_LINUX_DEFAULT gpu_unlock.targets=0000:01:00.0', config)
        self.assertIn('gpu_unlock.resume=0', config)
        self.assertIn('GRUB_TIMEOUT_STYLE=menu', config)
        self.assertNotIn('GRUB_DEFAULT=', config)

    def test_all_multiple_devices_and_shell_injection_are_rejected(self):
        for value in ('all', '0000:01:00.0,0000:06:00.0', '0000:01:00.0;reboot', '$(reboot)'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                render_settings(value)

    def test_recovery_uses_independent_stock_files_without_unlock(self):
        uuid = '11111111-2222-3333-4444-555555555555'
        entry = render_recovery('6.12.10-test', uuid, 'BOOT_IMAGE=/boot/vmlinuz-test root=UUID=' + uuid + ' ro quiet')
        self.assertIn('linux /boot/dentro-gpu-stock/vmlinuz root=UUID=' + uuid, entry)
        self.assertIn('initrd /boot/dentro-gpu-stock/initrd.img', entry)
        self.assertNotIn('gpu_unlock.', entry)
        self.assertNotIn('BOOT_IMAGE=', entry)

    def test_recovery_rejects_unlock_arguments_and_unexpected_root(self):
        uuid = '11111111-2222-3333-4444-555555555555'
        for options in ('root=UUID=' + uuid + ' gpu_unlock.targets=all', 'root=/dev/other'):
            with self.subTest(options=options), self.assertRaises(ValueError):
                render_recovery('6.12.10-test', uuid, options)


class PersistentGPUFileTest(unittest.TestCase):
    def test_managed_files_are_recorded_without_replacing_existing_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            destination = run / 'host/config'
            receipt = {'files': {}, 'stage': 'starting'}
            _record(run, receipt, destination, text='original')
            saved = json.loads((run / 'persistent-install.json').read_text())
            self.assertIn(str(destination), saved['files'])
            with self.assertRaises(FileExistsError):
                _record(run, receipt, destination, text='replacement')
            self.assertEqual(destination.read_text(), 'original')


class PersistentGPUHookTest(unittest.TestCase):
    def test_missing_module_does_not_break_an_older_stock_kernel_update(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            modinfo = directory / 'modinfo'
            modinfo.write_text('#!/bin/sh\nexit 1\n')
            modinfo.chmod(0o755)
            hook = directory / 'hook'
            hook.write_text(render_hook())
            environment = dict(os.environ, PATH=str(directory) + ':' + os.environ['PATH'], version='older-fixture')
            result = subprocess.run(['/bin/sh', str(hook)], env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('keeping this kernel stock', result.stderr)


if __name__ == '__main__':
    unittest.main()
