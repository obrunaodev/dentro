import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('private_compare', Path(__file__).resolve().parents[2] / 'tools/st16_private_compare.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PrivateCompareTests(unittest.TestCase):
    def test_changed_or_added_owned_group_is_detected(self):
        before = {'scope': 'private_user_owned_rows_only', 'complete': True,
                  'system_identifier': module.EXPECTED, 'manifest_sha256': 'm',
                  'private_state': {'users.id': {'rows': 2, 'sha256': 'one'}}}
        after = copy.deepcopy(before)
        self.assertTrue(module.compare(before, after)['matched'])
        after['private_state']['users.id']['sha256'] = 'two'
        self.assertEqual(module.compare(before, after)['differences'], ['users.id'])
        after = copy.deepcopy(before)
        after['private_state']['new.owner_id'] = {'rows': 0, 'sha256': 'empty'}
        self.assertFalse(module.compare(before, after)['matched'])
        after['manifest_sha256'] = 'wrong'
        with self.assertRaises(ValueError):
            module.compare(before, after)


if __name__ == '__main__':
    unittest.main()
