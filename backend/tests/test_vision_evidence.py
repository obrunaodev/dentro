import json
import unittest
from unittest.mock import patch

from app.document_quality import vision_verification
from app.document_stages import _verified_vision_page
from app.vision_evidence import VERIFICATION_VERSION, numeric_regions
from app.pdf_ocr import _focused_words
import test_document_pipeline as pipeline_tests


COORDINATES = b'''<html xmlns="http://www.w3.org/1999/xhtml"><body><doc><page width="595" height="842">
<flow><block><line><word xMin="10" yMin="20" xMax="80" yMax="32">2247751</word></line></block></flow>
</page></doc></body></html>'''


class NumericEvidenceTest(unittest.TestCase):
    setUp = pipeline_tests.ProgressiveDocumentTest.setUp
    register = pipeline_tests.ProgressiveDocumentTest.register

    def verify(self, extra='2247751', region_text='2247751', uncertain=False, confidence=95):
        text = 'Official publication with salary details and application information reference number ' + extra
        document = self.register(text=text.replace(extra, '2247751'))
        path = str(self.root / 'source-archive' / document['archive_key'])
        calls = []
        def run(command):
            calls.append(command)
            if command[0] == 'pdftotext':
                return COORDINATES
            if command[0] == 'tesseract':
                return ('page_num\tblock_num\tpar_num\tline_num\tconf\ttext\n1\t1\t1\t1\t95\t' + region_text + '\n').encode()
            return b''
        full_ocr = {'text': text.replace(extra, ''), 'confidence': confidence}
        with patch('app.document_stages.recognize_page', return_value=full_ocr), \
                patch('app.document_stages._bounded_output', side_effect=run), \
                patch('app.pdf_ocr.shutil.which', side_effect=lambda executable: executable):
            page = _verified_vision_page(path, 1, {'text': text, 'uncertain': uncertain}, 'fixture-model')
        return page, calls

    def test_number_omitted_by_full_ocr_requires_native_and_regional_confirmation(self):
        page, calls = self.verify()
        self.assertTrue(page['independent_verification'])
        self.assertEqual(page['verification_version'], VERIFICATION_VERSION)
        self.assertEqual(page['verification']['numeric_regions']['confirmed'], ['2247751'])
        self.assertTrue(any(command[0] == 'pdftoppm' and '-x' in command for command in calls))
        self.assertFalse(any('whitelist' in arg for command in calls for arg in command))

    def test_hallucinated_number_absent_from_native_content_is_rejected(self):
        page, calls = self.verify(extra='3100')
        self.assertFalse(page['independent_verification'])
        self.assertFalse(any(command[0] == 'tesseract' for command in calls))

    def test_native_number_without_rendered_confirmation_is_rejected(self):
        page, _ = self.verify(region_text='2241751')
        self.assertFalse(page['independent_verification'])

    def test_contextual_crop_confirms_only_high_confidence_exact_numeric_word(self):
        tight = {'text': '', 'confidence': 0, 'candidates': []}
        contextual = {'text': '2247751º', 'confidence': 94, 'candidates': [
            {'text': '2247751º', 'confidence': 94, 'psm': '6'}]}
        with patch('app.vision_evidence.recognize_region', side_effect=[tight, contextual]) as ocr:
            page, _ = self.verify()
        self.assertTrue(page['independent_verification'])
        self.assertTrue(ocr.call_args.kwargs['contextual'])
        self.assertEqual(page['verification']['numeric_regions']['regions'][0]['method'], 'contextual')
        contextual['candidates'][0]['text'] = '2247751 99'
        with patch('app.vision_evidence.recognize_region', side_effect=[tight, contextual]):
            page, _ = self.verify()
        self.assertFalse(page['independent_verification'])
        contextual['candidates'][0].update(text='2247751º', confidence=74.9)
        with patch('app.vision_evidence.recognize_region', side_effect=[tight, contextual]):
            page, _ = self.verify()
        self.assertFalse(page['independent_verification'])

    def test_missing_context_ocr_dependency_keeps_number_unverified(self):
        tight = {'text': '', 'confidence': 0, 'candidates': []}
        with patch('app.vision_evidence.recognize_region', side_effect=[tight, None]):
            page, _ = self.verify()
        self.assertFalse(page['independent_verification'])
        self.assertEqual(page['verification']['missing_numbers'], ['2247751'])

    def test_context_cannot_borrow_neighbor_number(self):
        header = b'level\tleft\ttop\twidth\theight\tconf\ttext\n'
        rows = header + b'5\t10\t10\t20\t20\t95\t7\n5\t90\t90\t10\t10\t99\t8\n'
        self.assertEqual(_focused_words(rows, (0, 0, 40, 40)), [{'text': '7', 'confidence': 95.0}])
        self.assertEqual(_focused_words(rows, (45, 45, 10, 10)), [])
        self.assertEqual(_focused_words(rows, (0, 0, 15, 15)), [])

    def test_uncertainty_and_low_quality_ocr_cannot_be_overridden(self):
        for kwargs in ({'uncertain': True}, {'confidence': 74}):
            page, calls = self.verify(**kwargs)
            self.assertFalse(page['independent_verification'])
            self.assertEqual(calls, [])

    def test_coordinates_and_request_counts_are_bounded(self):
        self.assertEqual(len(numeric_regions(COORDINATES, ['2247751'])), 1)
        with self.assertRaisesRegex(ValueError, 'coordinates'):
            numeric_regions(COORDINATES.replace(b'xMin="10"', b'xMin="-10"'), ['2247751'])
        with self.assertRaisesRegex(ValueError, 'dimensions'):
            numeric_regions(COORDINATES.replace(b'width="595"', b'width="nan"'), ['2247751'])

    def test_only_explicit_revision_retries_prior_verifier_rejections(self):
        from app.document_pipeline import _vision_stage_pending
        stages = {stage: ({'text': 'Unresolved page'}, {'accepted': False}) for stage in ('native', 'layout', 'ocr')}
        stages['vision'] = ({'text': 'Earlier transcription', 'verification_version': 1},
                            {'accepted': False, 'reason': 'vision_not_independently_verified'})
        with patch.dict('os.environ', {'DENTRO_VISION_MODEL': ''}):
            self.assertFalse(_vision_stage_pending(stages))
            self.assertTrue(_vision_stage_pending(stages, VERIFICATION_VERSION))
            stages['vision'][0]['verification_version'] = VERIFICATION_VERSION
            self.assertFalse(_vision_stage_pending(stages, VERIFICATION_VERSION))
            with self.assertRaises(ValueError):
                _vision_stage_pending(stages, True)

    def test_full_ocr_word_agreement_threshold_is_unchanged(self):
        self.assertFalse(vision_verification('Official document salary analyst 5000',
            {'text': 'Completely unrelated words 5000', 'confidence': 99})['accepted'])
        for confidence in (float('nan'), True, -1, 101):
            with self.assertRaises(ValueError):
                vision_verification('Official document salary analyst 5000', {'text': '5000', 'confidence': confidence})
