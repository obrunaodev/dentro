import copy
import unittest

from tools.gpu_unlock_benchmark import compare_results


class UnlockBenchmarkComparisonTest(unittest.TestCase):
    def setUp(self):
        self.baseline = {'gpu_uuid': 'GPU-fixture', 'pci_bus_id': '0000:01:00.0', 'torch_version': 'fixture',
                         'cuda_version': 'fixture', 'driver_version': 'fixture', 'numerical_hashes': {'bf16': 'same'},
                         'telemetry': [{'power_limit_w': 350, 'graphics_mhz': 1200, 'memory_mhz': 5001}],
                         'measurements': [{'name': 'bf16-4096', 'median_ms': 20}]}

    def test_throughput_gain_does_not_hide_numerical_changes(self):
        current = copy.deepcopy(self.baseline)
        current['measurements'][0]['median_ms'] = 10
        result = compare_results(self.baseline, current)
        self.assertTrue(result['bit_identical'])
        self.assertEqual(result['speedups'][0]['throughput_ratio'], 2)
        current['numerical_hashes']['bf16'] = 'different'
        self.assertFalse(compare_results(self.baseline, current)['bit_identical'])

    def test_different_gpu_or_software_or_workloads_cannot_be_compared(self):
        for key in ('gpu_uuid', 'torch_version', 'measurements'):
            current = copy.deepcopy(self.baseline)
            current[key] = [] if key == 'measurements' else 'changed'
            with self.assertRaises(ValueError):
                compare_results(self.baseline, current)

    def test_clock_or_power_changes_cannot_be_claimed_as_unlock_gains(self):
        current = copy.deepcopy(self.baseline)
        current['telemetry'][0]['graphics_mhz'] = 1500
        with self.assertRaisesRegex(ValueError, 'settings changed'):
            compare_results(self.baseline, current)


if __name__ == '__main__':
    unittest.main()
