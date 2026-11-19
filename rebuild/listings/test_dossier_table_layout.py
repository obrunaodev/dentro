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

    def _certify(self, words, *readings, native=(), target_index=0):
        png = _png(self.image)
        regions = {'words': words, 'native': native}
        responses = [{'lines': [{'literal': line} if isinstance(line, str) else line for line in cell]}
                     for cell in readings]
        with (patch('rebuild.listings.dossier_table_cells.render_ocr_region', return_value=(png, {})),
              patch('rebuild.listings.dossier_table_cells.CellLineOCR') as client):
            client.return_value.certify.side_effect = responses
            raster = TableCellRaster(None, 1, regions, digest(png))
            return raster.certify_layout(words[target_index])

    def test_crossing_ocr_box_and_interleaved_columns_are_rebuilt_atomically(self):
        words = [_word(0, (37, 35, 174, 54)), _word(1, (148, 67, 173, 85)),
                 _word(2, (37, 67, 64, 85))]
        receipt = self._certify(words, ('FIRST', 'SECOND'), ('THIRD', 'FOURTH'))
        self.assertEqual(receipt['source_words'], words)
        self.assertEqual(receipt['literal'], 'FIRST\nSECOND\nTHIRD\nFOURTH')
        self.assertEqual([cell['interior_pixels'] for cell in receipt['cells']],
                         [(20, 22, 126, 118), (128, 22, 238, 118)])
        self.assertEqual([cell['source_word_orders'] for cell in receipt['cells']], [[0, 2], [0, 1]])

    def test_interleaved_contained_boxes_expand_to_the_adjacent_cell(self):
        words = [_word(0, (37, 35, 64, 54)), _word(1, (148, 67, 173, 85)),
                 _word(2, (37, 67, 64, 85))]
        receipt = self._certify(words, ('FIRST', 'SECOND'), ('THIRD', 'FOURTH'))
        self.assertEqual(receipt['source_words'], words)
        self.assertEqual(receipt['literal'], 'FIRST\nSECOND\nTHIRD\nFOURTH')

    def test_word_crossing_a_shared_rule_recovers_rows_in_reading_order(self):
        self.ink.rectangle((18, 59, 239, 60), fill='black')
        words = [_word(0, (37, 35, 174, 85))]
        receipt = self._certify(words, ('FIRST',), ('SECOND',), ('THIRD',), ('FOURTH',))
        self.assertEqual(receipt['literal'], 'FIRST\nSECOND\nTHIRD\nFOURTH')
        self.assertEqual([cell['interior_pixels'] for cell in receipt['cells']],
                         [(20, 22, 126, 59), (128, 22, 238, 59),
                          (20, 61, 126, 118), (128, 61, 238, 118)])

    def test_local_row_rule_stops_at_an_adjacent_merged_cell(self):
        self.ink.rectangle((18, 59, 127, 60), fill='black')
        words = [_word(0, (37, 35, 174, 85))]
        receipt = self._certify(words, ('FIRST',), ('RIGHT TOP', 'RIGHT BOTTOM'), ('SECOND',))
        self.assertEqual(receipt['literal'], 'FIRST\nRIGHT TOP\nRIGHT BOTTOM\nSECOND')
        self.assertEqual([cell['interior_pixels'] for cell in receipt['cells']],
                         [(20, 22, 126, 59), (128, 22, 238, 118), (20, 61, 126, 118)])

    def test_full_and_local_row_rules_share_one_enclosure(self):
        self.ink.rectangle((18, 59, 239, 60), fill='black')
        self.ink.rectangle((18, 91, 127, 92), fill='black')
        words = [_word(0, (37, 35, 174, 85))]
        receipt = self._certify(words, ('A',), ('B',), ('C',), ('D',))
        self.assertEqual(receipt['literal'], 'A\nB\nC\nD')
        self.assertEqual(len(receipt['cells']), 5)

    def test_interleaved_rows_expand_only_to_a_closed_enclosure(self):
        self.ink.rectangle((18, 59, 239, 60), fill='black')
        words = [_word(0, (37, 35, 51, 54)), _word(1, (148, 67, 173, 85)),
                 _word(2, (52, 35, 64, 54)), _word(3, (148, 35, 173, 54)),
                 _word(4, (37, 67, 64, 85))]
        receipt = self._certify(words, ('FIRST',), ('SECOND',), ('THIRD',), ('FOURTH',))
        self.assertEqual(receipt['source_words'], words)
        self.assertEqual(receipt['literal'], 'FIRST\nSECOND\nTHIRD\nFOURTH')
        self.ink.point((18, 95), fill='white')
        self.ink.point((19, 95), fill='white')
        self.assertIn('issue', self._certify(words))

    def test_tall_merged_cell_uses_the_layout_budget(self):
        self.image = Image.new('RGB', (280, 690), 'white')
        self.ink = ImageDraw.Draw(self.image)
        self.ink.rectangle((18, 20, 239, 660), outline='black', width=2)
        self.ink.rectangle((45, 330, 65, 341), fill='black')
        receipt = self._certify([_word(0, (43, 328, 68, 345))], ('MERGED',))
        self.assertEqual(receipt['literal'], 'MERGED')
        self.assertEqual(receipt['cells'][0]['interior_pixels'], (20, 22, 238, 659))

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

    def test_contiguous_antialiasing_on_rule_is_not_a_text_line(self):
        self.ink.line((20, 117, 125, 117), fill=(229, 229, 229))
        self.ink.point((20, 117), fill=(211, 211, 211))
        word = _word(0, (37, 35, 64, 54))
        receipt = self._certify([word], ('FIRST', 'SECOND'))
        self.assertEqual(receipt['cells'][0]['horizontal_rule_shoulders'], ((117, 229),))
        self.assertEqual(receipt['literal'], 'FIRST\nSECOND')
        self.ink.point((65, 117), fill=(218, 218, 218))
        self.assertEqual(self._certify([word])['issue'], 'layout_cell_lines_not_separated')

    def test_darker_uniform_rule_blend_keeps_nonuniform_glyph_ink(self):
        self.ink.line((20, 117, 125, 117), fill=(167, 167, 167))
        word = _word(0, (37, 35, 64, 54))
        receipt = self._certify([word], ('FIRST', 'SECOND'))
        self.assertEqual(receipt['cells'][0]['horizontal_rule_shoulders'], ((117, 167),))
        self.ink.point((65, 117), fill=(100, 100, 100))
        self.assertIn('issue', self._certify([word]))

    def test_uniform_vertical_rule_blend_is_separate_from_heading(self):
        self.ink.line((125, 22, 125, 117), fill=(196, 196, 196))
        word = _word(0, (37, 35, 64, 54))
        receipt = self._certify([word], ('FIRST', 'SECOND'))
        self.assertEqual(receipt['cells'][0]['vertical_rule_shoulders'], ((125, 196),))
        self.ink.point((125, 41), fill='black')
        self.assertEqual(self._certify([word])['issue'], 'layout_cell_ink_touches_rule')

    def test_complete_one_pixel_separator_keeps_both_lines(self):
        self.ink.rectangle((40, 38, 60, 81), fill='black')
        self.ink.line((40, 60, 60, 60), fill='white')
        word = _word(0, (37, 35, 64, 85))
        receipt = self._certify([word], ('FIRST', 'SECOND'))
        self.assertEqual(receipt['literal'], 'FIRST\nSECOND')

    def test_detached_mark_above_a_line_is_included_in_its_crop(self):
        self.ink.rectangle((45, 33, 48, 36), fill='black')
        words = [_word(0, (37, 33, 64, 54)), _word(1, (40, 69, 61, 82))]
        lines = ({'issue': 'cell_line_lacks_independent_coverage'},
                 {'literal': 'SECOND', 'source_band_pixels': (20, 69, 126, 82)})
        receipt = self._certify(words, lines, target_index=1)
        self.assertEqual(receipt['method'], 'bounded-table-cell-line')
        self.assertEqual(receipt['source_words'], words[1:])
        self.assertEqual(receipt['literal'], 'SECOND')
        self.ink.rectangle((45, 33, 48, 36), fill='white')
        self.ink.rectangle((65, 33, 68, 36), fill='black')
        receipt = self._certify(words, lines, target_index=1)
        self.assertEqual(receipt['issue'], 'layout_cell_lines_not_separated')

    def test_native_overlap_and_changed_numeric_text_stay_held(self):
        word = _word(0, (37, 35, 174, 54), '01')
        native = _word(1, (148, 67, 173, 85))
        self.assertEqual(self._certify([word], native=[native])['issue'], 'layout_source_span_unresolved')
        receipt = self._certify([word], ('11', 'SECOND'), ('THIRD', 'FOURTH'))
        self.assertEqual(receipt['issue'], 'layout_numeric_tokens_changed')

    def test_independent_line_replaces_only_its_original_span(self):
        words = [_word(0, (37, 35, 64, 54)), _word(1, (40, 69, 61, 82))]
        lines = ({'issue': 'cell_line_lacks_independent_coverage'},
                 {'literal': 'SECOND', 'source_band_pixels': (20, 69, 126, 82)})
        receipt = self._certify(words, lines, target_index=1)
        self.assertEqual(receipt['method'], 'bounded-table-cell-line')
        self.assertEqual(receipt['source_words'], words[1:])
        self.assertEqual(receipt['literal'], 'SECOND')
        self.assertEqual(receipt['cell_observation']['issue'], 'layout_cell_literal_unresolved')
        self.assertEqual(self._certify(words, lines)['issue'], 'layout_cell_literal_unresolved')

    def test_independent_line_holds_crossing_neighbors_changed_numbers_and_reordered_text(self):
        lines = ({'issue': 'cell_line_lacks_independent_coverage'},
                 {'literal': 'SECOND', 'source_band_pixels': (20, 69, 126, 82)})
        first = _word(0, (37, 35, 64, 70))
        second = _word(1, (40, 69, 61, 82))
        self.assertEqual(self._certify([first, second], lines, target_index=1)['issue'],
                         'layout_cell_literal_unresolved')
        first = _word(0, (37, 35, 64, 54))
        self.assertEqual(self._certify([first, second | {'text': '53'}], lines, target_index=1)['issue'],
                         'layout_cell_literal_unresolved')
        first, second = first | {'order': 1}, second | {'order': 0}
        self.assertEqual(self._certify([second, first], lines)['issue'], 'layout_cell_literal_unresolved')
