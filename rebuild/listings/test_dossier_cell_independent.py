"""Exercise independent cell OCR policy and the packaged offline model."""
import os
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from rebuild.listings.dossier_cell_independent import independent_agreement
from rebuild.listings.dossier_cell_line_ocr import CellLineOCR, _covers_line, _short_label_disputed
from rebuild.listings.dossier_table_rows import _SCALE
from rebuild.native.rapid_line import observe_line


def _observations(text, scores=None):
    values = [1.] * len(text) if scores is None else scores
    return [{'literal': text, 'glyph_scores': values, 'input_sha256': str(i)} for i in range(3)]


class IndependentCellTests(unittest.TestCase):
    def test_short_label_with_competing_focused_read_requires_another_engine(self):
        variant = {'words': [{'text': 'AB', 'confidence': 70}], 'issues': [],
                   'issue': 'cell_line_geometry_or_coverage_unresolved'}
        self.assertTrue(_short_label_disputed('ABC', [variant]))
        self.assertFalse(_short_label_disputed('AB', [variant]))
        self.assertFalse(_short_label_disputed('ABCDEF', [variant]))
        self.assertFalse(_short_label_disputed('123', [variant]))
        self.assertFalse(_short_label_disputed('ABC', [variant | {'issues': ['clipped']}]))

    def test_matching_single_engine_reads_cannot_publish_a_disputed_label(self):
        source = Image.new('RGB', (24, 10), 'white')
        ImageDraw.Draw(source).rectangle((2, 0, 8, 9), fill='black')
        word = {'bbox': [edge * _SCALE for edge in (2, 0, 9, 10)],
                'confidence': 90, 'text': 'ABC', 'order': 0}
        preferred = {'words': [word], 'issues': []}
        rival = {'words': [word | {'text': 'AB', 'bbox': [edge * _SCALE for edge in (2, 0, 8, 10)]}],
                 'issues': []}
        rows = [tuple(range(2, 9)) for _ in range(10)]
        ocr = object.__new__(CellLineOCR)
        ocr.independent, ocr.deadline = True, time.monotonic() + 10
        with (patch.object(ocr, '_observe', side_effect=[rival, preferred.copy(), preferred.copy(), preferred.copy()]),
              patch('rebuild.listings.dossier_cell_line_ocr.observe_line',
                    return_value={'observations': _observations('AB(*)')})):
            receipt = ocr._certify_band(source, source.convert('L'), rows, (0, 10), (0, 0), [word])
        self.assertNotIn('literal', receipt)
        self.assertEqual(receipt['issue'], 'short_cell_label_has_competing_readings')

    def test_rescaled_word_can_cover_attached_subpixel_ink(self):
        rows = [(), (3, 4, 5), (3, 4, 5), ()]
        word = {'bbox': [edge * _SCALE for edge in (3, 1, 5.25, 3)]}
        self.assertFalse(_covers_line([word], rows, (0, 4), (0, 0, 8, 4)))
        self.assertTrue(_covers_line([word], rows, (0, 4), (0, 0, 8, 4), pixel_edges=True))

    def test_unowned_and_ambiguous_edge_ink_remains_held(self):
        word = {'bbox': [edge * _SCALE for edge in (3, 1, 5.25, 3)]}
        neighbor = {'bbox': [edge * _SCALE for edge in (5.8, 1, 7, 3)]}
        for words, rows in (([word], [(), (3, 5), (3,), ()]),
                            ([word], [(), (3, 4, 5, 6), (3, 4, 5), ()]),
                            ([word, neighbor], [(), (3, 4, 5, 6), (3, 4, 5, 6), ()])):
            with self.subTest(words=words, rows=rows):
                self.assertFalse(_covers_line(words, rows, (0, 4), (0, 0, 8, 4), pixel_edges=True))

    def test_disputed_letter_uses_its_own_score_in_all_profiles(self):
        text = 'na área'
        observations = _observations(text, [1., 1., .6, .999, 1., 1., 1.])
        result = independent_agreement(observations, [text, 'na area'], 'na area')
        self.assertEqual(result['literal'], text)
        self.assertEqual(result['disputed_offsets'], [3])
        observations[0]['glyph_scores'] = [1., 1., .6, .94, 1., 1., 1.]
        self.assertEqual(independent_agreement(observations, [text, 'na area'], 'na area')['issue'],
                         'independent_cell_glyph_score_below_threshold')

    def test_digits_punctuation_and_spacing_cannot_be_reinterpreted(self):
        for text, rival in [('Nota 2,0', 'Nota 20'), ('Nota 2,0', 'Nota 2.0'), ('Nota 2,0', 'Nota 3,0'),
                            ('Boa prova', 'Bo a prova'), ('Boa prova', 'Boa,prova')]:
            with self.subTest(rival=rival):
                result = independent_agreement(_observations(text), [text, rival], text)
                self.assertEqual(result['issue'], 'independent_cell_difference_changes_structure')

    def test_matching_block_without_complete_source_ink_cannot_validate(self):
        result = independent_agreement(_observations('edital'), [], 'edital')
        self.assertEqual(result['issue'], 'independent_cell_text_lacks_complete_ink_coverage')

    def test_stable_bbox_supported_literal_requires_distinct_readings(self):
        observations = _observations('cargo em')
        observations[-1]['literal'] = 'cargo cm'
        result = independent_agreement(observations, ['cargo em'], 'cargo cm')
        self.assertEqual(result['issue'], 'independent_cell_profiles_disagree')
        observations[-1] = observations[0]
        result = independent_agreement(observations, ['cargo em'], 'cargo cm')
        self.assertEqual(result['issue'], 'independent_cell_profiles_not_distinct')

    @unittest.skipUnless(os.environ.get('DENTRO_TEST_PACKAGED_RAPIDOCR') == '1', 'pinned document image required')
    def test_offline_pinned_model_reads_original_color_and_scaled_views(self):
        image = Image.new('RGB', (330, 42), 'white')
        ink = ImageDraw.Draw(image)
        ink.text((12, 1), 'CONCURSO EDITAL', fill=(10, 16, 25), font_size=32)
        observation = observe_line(image, time.monotonic() + 18)
        result = independent_agreement(observation['observations'], ['CONCURSO EDITAL'], 'CONCURSO EDITAL')
        self.assertEqual(result.get('literal'), 'CONCURSO EDITAL', observation)
        self.assertEqual(observation['engine'], 'opencv-dnn-cpu')
