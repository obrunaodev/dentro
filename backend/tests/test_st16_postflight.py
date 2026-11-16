import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[2] / 'tools'


def load(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict('os.environ', {'ST16_DATABASE_URL': 'host=/socket dbname=dentro',
                                   'ST16_INSPECT_DEADLINE': '1794789660'}):
        spec.loader.exec_module(module)
    return module


class PostflightTests(unittest.TestCase):
    def test_ranges_include_both_endpoints_and_have_no_overlap(self):
        module = load('st16_post_observation_ranges')
        bounds = module.range_bounds(-2, 10002)
        self.assertEqual(bounds, [(-2, 9997), (9998, 10002)])
        self.assertTrue(all(left[1] + 1 == right[0] for left, right in zip(bounds, bounds[1:])))

    def test_large_reference_tables_are_checked_first(self):
        module = load('st16_post_tables')
        self.assertEqual(module.ordered_tables({'z', 'source_runs', 'worker_jobs', 'a'}),
                         ['worker_jobs', 'source_runs', 'a', 'z'])


if __name__ == '__main__':
    unittest.main()
