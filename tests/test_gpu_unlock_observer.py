import json
import unittest

from tools.gpu_unlock_observer import FIELDS, decode_kernel, decode_metrics


class GPUObserverTest(unittest.TestCase):
    def test_metrics_keep_unsupported_sensors_explicit(self):
        row = ['0', 'GPU-example', '00000000:01:00.0', '90', '50', '61', '[N/A]',
               '65', '220.1', '370', '1200', '5001', '10000', '24576', 'P2', '0x0']
        result = decode_metrics(', '.join(row) + '\n')
        self.assertEqual(result[0]['temperature.memory'], '[N/A]')
        self.assertEqual(result[0]['power.draw'], '220.1')
        self.assertEqual(set(result[0]), set(FIELDS))

    def test_incomplete_metrics_fail_instead_of_shifted_columns(self):
        for output in ('', '0, GPU-example\n'):
            with self.assertRaises(ValueError):
                decode_metrics(output)

    def test_kernel_events_keep_cursor_and_only_gpu_messages(self):
        entries = [{'MESSAGE': message, '_BOOT_ID': 'boot-example', '__REALTIME_TIMESTAMP': '1000'}
                   for message in ('unrelated kernel message', 'NVRM: Xid (PCI:0000:01:00): 79',
                                   'pci 0000:01:00.0: gpu_unlock: unlocked')]
        events, cursor = decode_kernel('\n'.join(json.dumps(entry) for entry in entries) + '\n-- cursor: example\n')
        self.assertEqual(len(events), 2)
        self.assertEqual(cursor, 'example')


if __name__ == '__main__':
    unittest.main()
