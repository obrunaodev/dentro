"""Exercise pixel bounds, reading order and abstention on dynamic table layouts."""
import io
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from rebuild.institutions.source import digest
from rebuild.listings.dossier_table_cells import TableCellRaster
from rebuild.listings.dossier_table_rows import _SCALE


def _word(order, box, text='source'):
    return {'order': order, 'bbox': [pixel * _SCALE for pixel in box], 'text': text, 'confidence': 90}


def _png(image):
    with io.BytesIO() as out:
        image.save(out, format='PNG')
        return out.getvalue()


class TableLayoutTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new('RGB', (280, 150), 'white')
        self.ink = ImageDraw.Draw(self.image)
        self.ink.rectangle((18, 20, 239, 119), outline='black', width=2)
        self.ink.rectangle((126, 20, 127, 119), fill='black')
        for left in (40, 150):
            self.ink.rectangle((left, 38, left + 20, 49), fill='black')
            self.ink.rectangle((left, 69, left + 20, 81), fill='black')

    def _certify(self, words, *readings, native=()):
        png = _png(self.image)
        regions = {'words': words, 'native': native}
        responses = [{'lines': [{'literal': text} for text in cell]} for cell in readings]
        with (patch('rebuild.listings.dossier_table_cells.render_ocr_region', return_value=(png, {})),
              patch('rebuild.listings.dossier_table_cells.CellLineOCR') as client):
            client.return_value.certify.side_effect = responses
            raster = TableCellRaster(None, 1, regions, digest(png))
            return raster.certify_layout(words[0])

    def test_crossing_ocr_box_and_interleaved_columns_are_rebuilt_atomically(self):
        words = [_word(0, (37, 35, 174, 54)), _word(1, (148, 67, 173, 85)),
                 _word(2, (37, 67, 64, 85))]
        receipt = self._certify(words, ('FIRST', 'SECOND'), ('THIRD', 'FOURTH'))
        self.assertEqual(receipt['source_words'], words)
        self.assertEqual(receipt['literal'], 'FIRST\nSECOND\nTHIRD\nFOURTH')
        self.assertEqual([cell['interior_pixels'] for cell in receipt['cells']],
                         [(20, 22, 126, 118), (128, 22, 238, 118)])

    def test_interleaved_contained_boxes_expand_to_the_adjacent_cell(self):
        words = [_word(0, (37, 35, 64, 54)), _word(1, (148, 67, 173, 85)),
                 _word(2, (37, 67, 64, 85))]
        receipt = self._certify(words, ('FIRST', 'SECOND'), ('THIRD', 'FOURTH'))
        self.assertEqual(receipt['source_words'], words)
        self.assertEqual(receipt['literal'], 'FIRST\nSECOND\nTHIRD\nFOURTH')

    def test_small_empty_ocr_overhang_does_not_clip_the_full_cell(self):
        words = [_word(0, (37, 17, 64, 54)), _word(1, (37, 67, 64, 85))]
        receipt = self._certify(words, ('FIRST', 'SECOND'))
        self.assertEqual(receipt['literal'], 'FIRST\nSECOND')
        self.ink.point((41, 19), fill='black')
        self.assertEqual(self._certify(words)['issue'], 'layout_source_span_unresolved')

    def test_unrelated_intervening_word_stays_held(self):
        words = [_word(0, (37, 35, 174, 54)), _word(1, (75, 128, 100, 142)),
                 _word(2, (37, 67, 64, 85))]
        self.assertEqual(self._certify(words)['issue'], 'layout_source_span_unresolved')

    def test_visible_ink_at_bottom_rule_stays_held(self):
        self.ink.rectangle((46, 90, 49, 119), fill='black')
        word = _word(0, (37, 35, 174, 54))
        self.assertEqual(self._certify([word])['issue'], 'layout_cell_ink_touches_rule')

    def test_faint_cell_marks_are_not_treated_as_blank(self):
        self.ink.rectangle((130, 23, 236, 117), fill='white')
        self.ink.point((150, 40), fill=(169, 169, 169))
        word = _word(0, (37, 35, 174, 54))
        receipt = self._certify([word], ('FIRST', 'SECOND'))
        self.assertEqual(receipt['issue'], 'layout_cell_lines_not_separated')

    def test_native_overlap_and_changed_numeric_text_stay_held(self):
        word = _word(0, (37, 35, 174, 54), '01')
        native = _word(1, (148, 67, 173, 85))
        self.assertEqual(self._certify([word], native=[native])['issue'], 'layout_source_span_unresolved')
        receipt = self._certify([word], ('11', 'SECOND'), ('THIRD', 'FOURTH'))
        self.assertEqual(receipt['issue'], 'layout_numeric_tokens_changed')
