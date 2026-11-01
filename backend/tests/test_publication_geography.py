import unittest

from app.assessment import normalized
from app.publication_geography import issuer_geography
from reference_data import classification_states


class PublicationGeographyTest(unittest.TestCase):
    def resolve(self, name, jurisdiction):
        return issuer_geography({'name': name}, jurisdiction, classification_states(), normalized)

    def test_indirect_municipal_administration_uses_explicit_issuer_city(self):
        result = self.resolve('Empresa de Informática e Informação do Município de Belo Horizonte S/A - Prodabel',
                              'municipal')
        self.assertEqual(result, {'jurisdiction': 'municipal', 'state': 'MG', 'municipality_id': '3106200'})

    def test_state_institution_uses_explicit_state_name(self):
        self.assertEqual(self.resolve('Ministério Público do Estado de Minas Gerais', 'state'),
                         {'jurisdiction': 'state', 'state': 'MG'})

    def test_ambiguous_city_requires_state_qualification(self):
        self.assertIsNone(self.resolve('Prefeitura Municipal de Bom Jesus', 'municipal'))
        self.assertEqual(self.resolve('Prefeitura Municipal de Bom Jesus / PI', 'municipal'),
                         {'jurisdiction': 'municipal', 'state': 'PI', 'municipality_id': '2201903'})
        self.assertEqual(self.resolve('Prefeitura Municipal de Bom Jesus, Estado do Piauí', 'municipal'),
                         {'jurisdiction': 'municipal', 'state': 'PI', 'municipality_id': '2201903'})

    def test_federal_issuer_location_never_establishes_workplace(self):
        self.assertIsNone(self.resolve('Centro Federal de Educação do Estado de Minas Gerais', 'federal'))

    def test_mention_of_a_city_without_administrative_issuer_is_insufficient(self):
        self.assertIsNone(self.resolve('Comissão organizadora reunida em Belo Horizonte', 'municipal'))

    def test_invalid_external_issuer_is_rejected(self):
        with self.assertRaises(ValueError):
            issuer_geography({'name': None}, 'municipal', classification_states(), normalized)
