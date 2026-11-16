import copy
import unittest
from pathlib import Path

from publisher import extract_page, load_artifacts, load_municipal_page_proofs, validate


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / 'docs/verification/dentro-rebuild/evidence/c21-tribunal-diary-trace'


class PublisherEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy, cls.raw, cls.text = load_artifacts(
            ROOT / 'rebuild/publishers/tribunal_policy.json',
            EVIDENCE / 'dou-2025-07-31-section-3-page-212.pdf')

    def test_municipal_pages_reverify_against_retained_edition_sources(self):
        policy, proofs = load_municipal_page_proofs(ROOT / 'rebuild/publishers/municipal_policy.json')
        self.assertEqual(len(proofs), 2)
        self.assertEqual({row['receipt']['edition_id'] for row in proofs}, {7803, 7807})
        self.assertEqual({row['receipt']['page_number'] for row in proofs}, {11, 55})

    def test_municipal_receipt_tampering_is_rejected(self):
        import json
        import tempfile

        evidence = ROOT / 'docs/verification/dentro-rebuild/evidence/c22-shared-municipal-publisher'
        for field, value in (('edition_pdf_digest','0'*64),('page_digest','0'*64),('page_number',54),
                             ('issuer','Pretend issuer'),('act_identifier','Different act')):
            with tempfile.TemporaryDirectory() as temp:
                copied = Path(temp)
                for path in evidence.iterdir():
                    if path.is_file():
                        target = copied / path.name
                        if path.suffix == '.pdf' and path.stat().st_size > 1_000_000:
                            target.symlink_to(path)
                        else:
                            target.write_bytes(path.read_bytes())
                receipt_path = copied / 'act-493974-page-receipt.json'
                receipt = json.loads(receipt_path.read_text())
                receipt[field] = value
                receipt_path.write_text(json.dumps(receipt))
                with self.assertRaises(ValueError):
                    load_municipal_page_proofs(ROOT / 'rebuild/publishers/municipal_policy.json', copied)

    def test_tampered_issue_and_page_pdf_bytes_are_rejected(self):
        import tempfile

        evidence = ROOT / 'docs/verification/dentro-rebuild/evidence/c22-shared-municipal-publisher'
        for filename in ('edition-7803.pdf', 'act-493974-page-55.pdf'):
            with tempfile.TemporaryDirectory() as temp:
                copied = Path(temp)
                for path in evidence.iterdir():
                    if not path.is_file():
                        continue
                    target = copied / path.name
                    if path.suffix == '.pdf' and path.stat().st_size > 1_000_000:
                        target.symlink_to(path)
                    else:
                        target.write_bytes(path.read_bytes())
                target = copied / filename
                original = target.read_bytes()
                if target.is_symlink():
                    target.unlink()
                target.write_bytes(original + b'tampered')
                with self.assertRaises(ValueError):
                    load_municipal_page_proofs(ROOT / 'rebuild/publishers/municipal_policy.json', copied)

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
