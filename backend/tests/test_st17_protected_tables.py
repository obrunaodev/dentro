import unittest
import importlib.util
from pathlib import Path

spec=importlib.util.spec_from_file_location('collector',Path(__file__).resolve().parents[2] / 'tools/st17_protected_tables.py')
collector=importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)


class ProtectedTablesTests(unittest.TestCase):
    def test_exact_labelled_fixture_is_required(self):
        fixture = {'run_id': 10, 'observation_id': 21, 'source_id': 'st17-isolated-concurrency-fixture'}
        plan = {'ceiling': 20}
        run = (10, fixture['source_id'], 'partial', {'st17_isolated_fixture': True})
        self.assertIsNone(collector.fixture_error(fixture, plan, run))
        for bad in [(11, *run[1:]), (10, 'unrelated', *run[2:]), (*run[:3], {})]:
            self.assertIsNotNone(collector.fixture_error(fixture, plan, bad))
        fixture['observation_id'] = 20
        self.assertIsNotNone(collector.fixture_error(fixture, plan, run))

    def test_large_tables_are_prioritized_without_omitting_others(self):
        names = {'source_runs', 'worker_jobs', 'a', 'z'}
        self.assertEqual(collector.ordered_tables(names), ['worker_jobs', 'source_runs', 'a', 'z'])


if __name__ == '__main__':
    unittest.main()
