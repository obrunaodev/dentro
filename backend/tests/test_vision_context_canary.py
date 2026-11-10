"""Verify contextual numeric corroboration against an archived public PDF page."""
import hashlib
import json
import os
from pathlib import Path
import unittest

from app.document_quality import page_quality
from app.document_stages import _verified_vision_page
from app.ingestion_pdf import native_batch
from app.vision_evidence import VERIFICATION_VERSION


@unittest.skipUnless(os.environ.get('DENTRO_OFFICIAL_TCE_PDF') and os.environ.get('DENTRO_RECORDED_VISION_PAGE'),
                     'original official PDF and private recorded vision response are required')
class OfficialContextEvidenceTest(unittest.TestCase):
    def test_recorded_numeric_superscript_is_independently_corroborated(self):
        path = Path(os.environ['DENTRO_OFFICIAL_TCE_PDF'])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
                         '69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936')
        recorded = json.loads(Path(os.environ['DENTRO_RECORDED_VISION_PAGE']).read_text())
        self.assertFalse(recorded['validation']['accepted'])
        original = recorded['page']
        self.assertEqual(original['page'], 9)
        native = native_batch(str(path), first=9, count=1, timeout=30)['pages'][0]
        result = _verified_vision_page(str(path), 9,
            {'text': original['text'], 'uncertain': original['uncertain']}, original['model'])
        self.assertEqual(result['verification_version'], VERIFICATION_VERSION)
        self.assertTrue(result['independent_verification'])
        proof = result['verification']['numeric_regions']
        self.assertIn('7', proof['confirmed'])
        self.assertTrue(any(region['number'] == '7' and region['method'] == 'contextual'
                            and region['confidence'] >= 75 for region in proof['regions']))
        self.assertTrue(page_quality(result, 'vision', native)['accepted'])
