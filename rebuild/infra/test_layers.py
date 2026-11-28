import json
import unittest

from rebuild.infra.layers import ALLOW, ORDER, layer, modules, violations


class LayerBoundary(unittest.TestCase):
    def test_every_module_has_a_layer(self):
        for module in modules():
            with self.subTest(module=module):
                self.assertIn(layer(module), ORDER)

    def test_no_import_points_to_a_higher_layer_outside_the_allow_list(self):
        allowed = {tuple(pair) for pair in json.loads(ALLOW.read_text())}
        found = set(violations())
        self.assertEqual(sorted(found - allowed), [], 'new import from a higher layer')
        self.assertEqual(sorted(allowed - found), [],
                         'allow-list entry no longer occurs; rerun `python -m rebuild.infra.layers --write`')


if __name__ == '__main__':
    unittest.main()
