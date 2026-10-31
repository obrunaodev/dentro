import unittest
from dataclasses import replace

from app.domain import Opportunity, publication_category
from app.security import hash_password, verify_password


class PublicationRulesTest(unittest.TestCase):
    def setUp(self):
        self.item = Opportunity('1', 'Analista de TI', 'Órgão', 'federal', 'published',
                                'confirmed_it', 'MG', 'statutory', 'concurso',
                                'https://example.org/edital')

    def test_federal_eligibility_is_independent_of_user_regions(self):
        self.assertEqual(publication_category(self.item), 'confirmed')
        self.assertEqual(publication_category(replace(self.item, workplace='DF')), 'confirmed')
        self.assertEqual(publication_category(replace(self.item, workplace='SP')), 'confirmed')
        self.assertEqual(publication_category(replace(self.item, workplace=None)), 'review')

    def test_unknown_roles_only_visible_for_authorizations(self):
        unknown = replace(self.item, role_status='unconfirmed')
        self.assertEqual(publication_category(unknown), 'review')
        self.assertEqual(publication_category(replace(unknown, status='authorized')), 'unconfirmed')
        self.assertEqual(publication_category(replace(unknown, status='authorized', selection_kind='unknown')), 'review')

    def test_unknown_selection_and_regime_are_reviewed(self):
        self.assertEqual(publication_category(replace(self.item, regime='unknown')), 'review')
        self.assertEqual(publication_category(replace(self.item, selection_kind='unknown')), 'review')
        self.assertEqual(publication_category(replace(self.item, selection_kind='simplified')), 'excluded')
        self.assertEqual(publication_category(replace(self.item, role_status='other')), 'excluded')
        self.assertEqual(publication_category(replace(self.item, requires_review=True)), 'review')

    def test_password_hash_is_salted_and_verifiable(self):
        first = hash_password('123456')
        self.assertNotEqual(first, hash_password('123456'))
        self.assertTrue(verify_password('123456', first))
        self.assertFalse(verify_password('wrong', first))
        self.assertFalse(verify_password('wrong', 'invalid'))


if __name__ == '__main__':
    unittest.main()
