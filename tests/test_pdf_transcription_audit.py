import unittest

from tools.audit_pdf_transcription import audit_transcriptions, compare_text, consecutive_repetition


class TranscriptionAuditTests(unittest.TestCase):
    def test_consecutive_loop_is_detected(self):
        phrase = 'one two three four five six seven eight '
        result = consecutive_repetition(phrase * 4 + 'finished')
        self.assertEqual(result['longest_consecutive_run']['repeated_words'], 32)
        self.assertEqual(result['longest_consecutive_run']['start_word'], 0)

    def test_nonconsecutive_headers_are_not_reported_as_loops(self):
        header = 'one two three four five six seven eight '
        text = header + 'first notice ' + header + 'second notice ' + header
        self.assertIsNone(consecutive_repetition(text)['longest_consecutive_run'])

    def test_ocr_disagreement_is_not_automatically_hallucination(self):
        result = audit_transcriptions({'model': 'salary 5.516,72 code 0032972b'},
            'salary 5.516,72 code 0032972b', {'text': 'salary 5.516,72 code 00329726', 'confidence': 90})
        self.assertEqual(result['model']['numbers_absent_from_both'], [])
        self.assertEqual(result['model']['against_ocr']['candidate_only_numbers'], ['0032972'])

    def test_number_absent_from_both_references_is_exposed(self):
        result = audit_transcriptions({'model': 'notice 999 date 2026'},
            'notice 123 date 2026', {'text': 'notice 123 date 2026', 'confidence': 90})
        self.assertEqual(result['model']['numbers_absent_from_both'], ['999'])

    def test_coverage_and_agreement_have_different_denominators(self):
        result = compare_text('alpha beta', 'alpha beta gamma delta')
        self.assertEqual(result['candidate_word_agreement'], 1)
        self.assertEqual(result['reference_word_coverage'], .5)

    def test_empty_reference_does_not_imply_complete_coverage(self):
        self.assertIsNone(compare_text('alpha', '')['reference_word_coverage'])

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(ValueError):
            compare_text(None, 'text')
        with self.assertRaises(ValueError):
            consecutive_repetition('text', minimum_words=0)
        with self.assertRaises(ValueError):
            audit_transcriptions({'model': None}, '', {'text': '', 'confidence': 0})
        with self.assertRaises(ValueError):
            audit_transcriptions({'model': 'text'}, '', {'text': '', 'confidence': float('nan')})


if __name__ == '__main__':
    unittest.main()
