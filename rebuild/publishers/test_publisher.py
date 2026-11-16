import copy
import unittest
from pathlib import Path

from publisher import extract_page, load_artifacts, validate


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / 'docs/verification/dentro-rebuild/evidence/c21-tribunal-diary-trace'


class PublisherEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy, cls.raw, cls.text = load_artifacts(
            ROOT / 'rebuild/publishers/tribunal_policy.json',
            EVIDENCE / 'dou-2025-07-31-section-3-page-212.pdf')

    def test_native_pdf_reextraction_matches_saved_digest(self):
        self.assertIn('EDITAL Nº 14 TRF DA 6ª REGIÃO', self.text)
        self.assertEqual(validate(self.policy, self.raw, extract_page(self.raw)), self.policy['reader']['page_digest'])

    def test_rejects_issuer_act_date_page_and_digest_mismatches(self):
        cases = (
            ('issuing_authority', 'Tribunal Regional Federal da 1ª Região'),
            ('act_identifier', 'EDITAL Nº 15 TRF DA 6ª REGIÃO'),
            ('act_date', '2025-07-29'),
            ('publication_date', '2025-08-01'),
            ('page', 213),
            ('page_digest', '0' * 64),
        )
        for field, wrong in cases:
            with self.subTest(field=field):
                candidate = copy.deepcopy(self.policy)
                candidate['reader'][field] = wrong
                with self.assertRaises(ValueError):
                    validate(candidate, self.raw, self.text)

    def test_rejects_wrong_issuer_act_text_or_body(self):
        for text in (self.text.replace('TRIBUNAL REGIONAL FEDERAL DA 6ª REGIÃO', 'TRIBUNAL REGIONAL FEDERAL DA 1ª REGIÃO'),
                     self.text.replace('EDITAL Nº 14', 'EDITAL Nº 15')):
            with self.assertRaises(ValueError):
                validate(self.policy, self.raw, text)
        with self.assertRaises(ValueError):
            validate(self.policy, self.raw + b' altered', self.text)


if __name__ == '__main__':
    unittest.main()
