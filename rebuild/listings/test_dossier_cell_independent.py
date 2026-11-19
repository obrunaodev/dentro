"""Exercise independent cell OCR policy and the packaged offline model."""
import os
import time
import unittest

from PIL import Image, ImageDraw

from rebuild.listings.dossier_cell_independent import independent_agreement
from rebuild.native.rapid_line import observe_line


def _observations(text, scores=None):
    values = [1.] * len(text) if scores is None else scores
    return [{'literal': text, 'glyph_scores': values, 'input_sha256': str(i)} for i in range(3)]


class IndependentCellTests(unittest.TestCase):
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
