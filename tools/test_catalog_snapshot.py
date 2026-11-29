import unittest

from tools.catalog_snapshot import compare, identities


ITEM = dict(contest_id='c1', revision=2, lifecycle='edital_published', institution='Prefeitura A',
            acts=[dict(act_id='b'), dict(act_id='a')])


class CatalogSnapshotTest(unittest.TestCase):
    def test_identities_keep_sorted_acts_and_reject_repeats(self):
        self.assertEqual(identities([ITEM])['c1']['acts'], ['a', 'b'])
        with self.assertRaises(ValueError):
            identities([ITEM, ITEM])

    def test_compare_reports_missing_added_and_changed(self):
        before = identities([ITEM, dict(ITEM, contest_id='c2')])
        after = identities([dict(ITEM, revision=3), dict(ITEM, contest_id='c3')])
        self.assertEqual(compare(before, after), {'missing': ['c2'], 'added': ['c3'], 'changed': ['c1']})
        self.assertEqual(compare(before, before), {'missing': [], 'added': [], 'changed': []})


if __name__ == '__main__':
    unittest.main()
