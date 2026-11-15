import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'ranges', Path(__file__).resolve().parents[2] / 'tools/st16_observation_ranges.py')
ranges = importlib.util.module_from_spec(spec)
with patch.dict('os.environ', {'ST16_DATABASE_URL': 'host=/socket dbname=dentro'}):
    spec.loader.exec_module(ranges)


class RangeAggregateTests(unittest.TestCase):
    def test_combines_counts_hashes_and_missing_runs(self):
        def part(rows, total, xor, missing):
            return {'origin': {'rows': rows, 'sha256_sum_mod_2_256': f'{total:064x}',
                               'sha256_xor': f'{xor:064x}', 'missing_runs': missing}}
        actual = ranges.combine([part(2, 3, 7, 0), part(0, 0, 0, 0), part(1, 5, 3, 1)], 'origin')
        self.assertEqual(actual, {'rows': 3, 'sha256_sum_mod_2_256': f'{8:064x}',
                                  'sha256_xor': f'{4:064x}', 'missing_runs': 1})


if __name__ == '__main__':
    unittest.main()
