"""Exercise original opening bytes and finite executive-office declarations without issuer borrowing."""
import base64
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from app.ingestion_opening_header import opening_preview_identity
from app.pdf_text import native_pdf_page

ARTIFACT = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-cgu-opening-canary.json'
ISSUER = 'Controladoria-Geral da União'


class ExecutiveOpeningTest(unittest.TestCase):
    def previews(self):
        for row in json.loads(ARTIFACT.read_text())['requests']:
            raw = gzip.decompress(base64.b64decode(row['body']))
            self.assertEqual(hashlib.sha256(raw).hexdigest(), row['sha256'])
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'opening.pdf'
                path.write_bytes(raw)
                yield [{**native_pdf_page(str(path), number), 'validation': {'accepted': True}} for number in (1, 2)]

    def test_both_original_opening_variants_prove_the_same_explicit_employer(self):
        for pages in self.previews():
            with self.subTest(header=pages[0]['text'][:100]):
                result = opening_preview_identity(pages, ISSUER)
                self.assertEqual(result['state'], 'verified')
                self.assertEqual(result['notice_id'], '1/2026')
                self.assertEqual(result['issued_on'], '2026-10-08')
                self.assertIsNone(result['published_on'])
                self.assertEqual(result['issuer']['name'], ISSUER)
                self.assertIn(result['issuer']['passage'], pages[0]['text'])

    def test_indirect_subject_and_unproved_header_aliases_are_rejected(self):
        for pages in self.previews():
            original = pages[0]['text']
            for text in (original.replace('tendo em vista a autorização', 'esclarece que o Banco Central, tendo em vista a autorização'),
                         original.replace('CGU – AFFC, DE', 'CGU – OUTRO, DE'),
                         original.replace('Controladoria-Geral da União, tendo', 'OUTRA INSTITUIÇÃO, tendo'),
                         original.replace('O Secretário-Executivo', 'Segundo o ato transcrito, O Secretário-Executivo'),
                         original.replace('O Secretário-Executivo', '“O Secretário-Executivo')):
                with self.subTest(text=text[:60]):
                    changed = [{**pages[0], 'text': text}, pages[1]]
                    self.assertEqual(opening_preview_identity(changed, ISSUER)['state'], 'unconfirmed')
