"""Test the raw-sample proof for a two-digit OCR ambiguity."""
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from rebuild.listings.dossier_embedded_number import certify_embedded_number
from rebuild.listings.dossier_table_rows import _SCALE


class EmbeddedNumberTests(unittest.TestCase):
    def setUp(self):
        self.source = Image.new('RGB', (60, 60), 'white')
        self.ink = ImageDraw.Draw(self.source)
        self.ink.rectangle((6, 6, 53, 53), outline='black')
        self.ink.ellipse((18, 21, 25, 32), outline='black')
        self.ink.line((30, 21, 30, 32), fill='black', width=3)
        self.ink.line((28, 32, 32, 32), fill='black')
        self.bounds = (7, 7, 53, 53)
        self.frame = ((6, 7), (6, 7), (53, 54), (53, 54))
        self.word = {'text': 'ol', 'bbox': [edge * _SCALE for edge in (18, 21, 33, 33)]}

    def _certify(self, tesseract='01', independent='01', covered=True):
        asset = {'placement': (0, 0, 60 * _SCALE, 60 * _SCALE)}
        bbox = [edge * _SCALE for edge in (18, 21, 33 if covered else 32, 33)]
        ocr = Mock(deadline=42)
        ocr._observe.return_value = {'words': [{'text': tesseract, 'confidence': 95, 'bbox': bbox}], 'issues': []}
        reads = [{'literal': independent, 'glyph_scores': [.999, .999], 'input_sha256': str(i)} for i in range(3)]
        with (patch('rebuild.listings.dossier_embedded_number.read_glyph_asset', return_value=(self.source, asset)),
              patch('rebuild.listings.dossier_embedded_number.observe_line', return_value={'observations': reads})):
            return certify_embedded_number(None, 1, ocr, self.word, self.bounds, self.frame)

    def test_certifies_complete_components_and_agreeing_recognizers(self):
        receipt = self._certify()
        self.assertEqual(receipt['literal'], '01')
        self.assertEqual([item['core_pixels'] for item in receipt['components']],
                         [(18, 21, 26, 33), (28, 21, 33, 33)])

    def test_holds_wrong_sequence_letter_or_cropped_ink(self):
        self.assertIsNone(self._certify(tesseract='10', independent='10'))
        self.assertIsNone(self._certify(independent='ol'))
        self.assertIsNone(self._certify(covered=False))

    def test_holds_additional_faint_ink_and_existing_numbers(self):
        self.word['text'] = '10'
        self.assertIsNone(self._certify())
        self.word['text'] = 'ol'
        self.ink.point((43, 30), fill=(254, 254, 254))
        self.assertIsNone(self._certify())
