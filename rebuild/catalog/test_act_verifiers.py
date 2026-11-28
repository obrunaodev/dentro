import unittest

from rebuild.catalog.act_intake import VERIFIERS
from rebuild.listings.date_range import PORTAL_READERS


class ActVerifiers(unittest.TestCase):
    def test_every_verified_protocol_has_a_portal_reader(self):
        # A verifier for a protocol that no reader produces could never receive a checkpoint.
        self.assertEqual(sorted(set(VERIFIERS) - set(PORTAL_READERS)), [])

    def test_verifiers_name_only_known_item_kinds(self):
        for protocol, kinds in VERIFIERS.items():
            with self.subTest(protocol=protocol):
                self.assertLessEqual(set(kinds), {'act', 'availability', 'organizer'})
                self.assertTrue(kinds)


if __name__ == '__main__':
    unittest.main()
