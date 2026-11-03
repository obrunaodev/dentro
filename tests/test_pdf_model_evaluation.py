import json
from pathlib import Path
import tempfile
import unittest

from tools.evaluate_pdf_model import check_required_text, load_cases, save_report


class PDFModelEvaluationTest(unittest.TestCase):
    def test_reference_checks_allow_case_accents_and_layout_whitespace(self):
        result = check_required_text('REMUNERAÇÃO:\nR$ 5.000,00\nAnalista   de TI',
                                     ['remuneracao:', 'R$ 5.000,00', 'Analista de TI'])
        self.assertTrue(result['all_facts_present'])
        self.assertEqual(result['checked_facts'], 3)

    def test_changed_amounts_and_missing_roles_fail_independent_facts(self):
        result = check_required_text('Técnico R$ 5.000,00', ['R$ 6.000,00', 'Analista'])
        self.assertFalse(result['all_facts_present'])
        self.assertEqual(result['missing_facts'], ['R$ 6.000,00', 'Analista'])

    def test_reference_amount_cannot_match_a_different_longer_number(self):
        result = check_required_text('R$ 15.000,00 e inscrição 0032972b', ['5.000,00', '32972b'])
        self.assertEqual(result['missing_facts'], ['5.000,00', '32972b'])

    def test_invalid_or_empty_reference_data_is_rejected(self):
        for text, required in ((None, ['x']), ('text', []), ('text', ['']), ('text', [4])):
            with self.subTest(text=text, required=required), self.assertRaises(ValueError):
                check_required_text(text, required)

    def test_manifest_resolves_real_files_and_rejects_duplicate_or_invalid_cases(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'source.pdf').write_bytes(b'%PDF fixture')
            manifest = root / 'cases.json'
            case = {'id': 'one', 'pdf': 'source.pdf', 'page': 1, 'required_text': ['Reference']}
            manifest.write_text(json.dumps([case]))
            self.assertEqual(load_cases(manifest)[0]['pdf'], str((root / 'source.pdf').resolve()))
            for cases in ([case, case], [{**case, 'page': True}], [{**case, 'page': 0}],
                          [{**case, 'required_text': []}], []):
                manifest.write_text(json.dumps(cases))
                with self.subTest(cases=cases), self.assertRaises(ValueError):
                    load_cases(manifest)

    def test_checkpoint_is_private_and_pending_results_are_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'evaluation.json'
            report = {'model': 'candidate', 'cases': []}
            save_report(path, report)
            self.assertEqual(json.loads(path.read_text()), report)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.with_suffix('.pending').write_text('interrupted write')
            with self.assertRaises(FileExistsError):
                save_report(path, {'cases': ['new']})
            self.assertEqual(json.loads(path.read_text()), report)
