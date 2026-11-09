"""Check omission, false-active and unresolved accounting independently of ingestion decisions."""
from copy import deepcopy
import hashlib
import tempfile
from pathlib import Path
import unittest

from tools.compare_ingestion_coverage import compare, verify_artifacts


class CoverageComparisonTest(unittest.TestCase):
    def setUp(self):
        self.expected = {'closed_world': True, 'as_of': '2026-11-06T12:00:00-03:00', 'cases': [
            {'id': 'open', 'disposition': 'active', 'required': {'stage': 'registration_open'}, 'evidence': [{}]},
            {'id': 'closed', 'disposition': 'excluded', 'evidence': [{}]},
            {'id': 'unknown', 'disposition': 'unresolved', 'evidence': [{}]}]}
        self.observed = {'as_of': self.expected['as_of'], 'cases': [
            {'id': 'open', 'active': True, 'stage': 'registration_open', 'last_successful_stage': 'authenticated_api'},
            {'id': 'closed', 'active': False, 'last_successful_stage': 'authenticated_api'}]}

    def test_unresolved_does_not_become_success_or_failure(self):
        result = compare(self.expected, self.observed)
        self.assertEqual(result['verified_cases'], ['open', 'closed'])
        self.assertEqual(result['unresolved_cases'], ['unknown'])
        self.assertEqual(result['gate'], 'incomplete')
        self.expected['cases'].pop()
        self.assertEqual(compare(self.expected, self.observed)['gate'], 'passed')

    def test_missing_and_unexpected_items_both_fail(self):
        self.observed['cases'] = [
            {'id': 'closed', 'active': True, 'last_successful_stage': 'authenticated_api'},
            {'id': 'unrelated', 'active': True, 'last_successful_stage': 'authenticated_api'}]
        result = compare(self.expected, self.observed)
        self.assertEqual(result['missing_expected'], ['open'])
        self.assertEqual(result['unexpected_active'], ['closed', 'unrelated'])
        self.assertEqual(result['gate'], 'failed')

    def test_sample_scope_does_not_label_other_active_contests_as_false_positives(self):
        self.expected['closed_world'] = False
        self.observed['cases'].append({'id': 'not-audited', 'active': True,
                                       'last_successful_stage': 'authenticated_api'})
        result = compare(self.expected, self.observed)
        self.assertEqual(result['unexpected_active'], [])
        self.assertEqual(result['outside_benchmark_scope'], ['not-audited'])
        self.assertEqual(result['gate'], 'incomplete')

    def test_absence_without_an_api_replay_does_not_prove_exclusion(self):
        self.observed['cases'].pop()
        result = compare(self.expected, self.observed)
        self.assertIn('closed', result['not_verified_end_to_end'])
        self.assertNotIn('closed', result['verified_cases'])

    def test_label_mismatch_does_not_pass(self):
        self.expected['cases'][0]['required']['role_status'] = 'unconfirmed'
        self.observed['cases'][0]['role_status'] = 'confirmed_it'
        self.assertEqual(compare(self.expected, self.observed)['field_mismatches'], ['open'])

    def test_missing_capture_field_is_unverified_rather_than_a_wrong_live_label(self):
        self.expected['cases'][0]['required']['role_status'] = 'unconfirmed'
        result = compare(self.expected, self.observed)
        self.assertEqual(result['field_mismatches'], [])
        self.assertEqual(result['missing_observation_fields'], [{'id':'open','fields':['role_status']}])
        self.assertNotIn('open', result['verified_cases'])
        self.assertEqual(result['gate'], 'incomplete')

    def test_clock_mismatch_and_duplicate_observations_are_rejected(self):
        changed = deepcopy(self.observed)
        changed['as_of'] = '2026-11-08T12:00:00-03:00'
        with self.assertRaises(ValueError):
            compare(self.expected, changed)
        changed = deepcopy(self.observed)
        changed['cases'].append(changed['cases'][0])
        with self.assertRaises(ValueError):
            compare(self.expected, changed)

    def test_retrospective_knowledge_is_explicit_and_cannot_masquerade_as_snapshot(self):
        self.observed.update(replay_mode='retrospective_effective_date',
            knowledge_as_of='2026-11-08T12:00:00-03:00', observations_backdated=False)
        result = compare(self.expected, self.observed)
        self.assertEqual(result['replay_mode'], 'retrospective_effective_date')
        self.assertEqual(result['knowledge_as_of'], self.observed['knowledge_as_of'])
        for change in ({'replay_mode': 'historical_snapshot'}, {'observations_backdated': True},
                       {'knowledge_as_of': '2026-11-05T12:00:00-03:00'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                compare(self.expected, {**self.observed, **change})

    def test_changed_artifact_and_path_escape_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'evidence'
            path.write_bytes(b'original capture')
            proof = {'artifact': 'evidence', 'artifact_sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
            expected = {'cases': [{'evidence': [proof]}]}
            verify_artifacts(expected, folder)
            path.write_bytes(b'changed capture')
            with self.assertRaises(ValueError):
                verify_artifacts(expected, folder)
            proof['artifact'] = '../outside'
            with self.assertRaises(ValueError):
                verify_artifacts(expected, folder)


class OfficialExpectedCasesTest(unittest.TestCase):
    def test_eleven_case_manifest_is_frozen_and_all_artifacts_match(self):
        import json
        root = Path(__file__).resolve().parents[2]
        expected = json.loads((root / 'docs/verification/ingestion-v2-c12-expected.json').read_text())
        self.assertEqual(len(expected['cases']), 11)
        self.assertFalse(expected['closed_world'])
        verify_artifacts(expected, root)
        cases = {case['id']: case for case in expected['cases']}
        self.assertEqual(cases['cefet-754-2026']['disposition'], 'excluded')
        self.assertEqual(cases['cefet-754-2026']['required'], {'admission_reason': 'temporary_selection'})
        self.assertEqual(cases['tce-mg-1-2025']['disposition'], 'excluded')
        for key in ('bcb-authorization-2026', 'anpd-authorization-2026'):
            self.assertEqual(cases[key]['required'], {'stage': 'authorized', 'role_status': 'unconfirmed'})
        self.assertEqual(cases['ifmg-1077-2026']['required']['stage'], 'registration_open')

    def test_cefet_exclusion_has_official_pdf_link_chain(self):
        import gzip
        root = Path(__file__).resolve().parents[2]
        article = gzip.decompress((root / 'backend/tests/fixtures/cefet-754-2026-official.html.gz').read_bytes()).decode()
        index = gzip.decompress((root / 'backend/tests/fixtures/cefet-754-2026-segep.html.gz').read_bytes()).decode()
        attachment = gzip.decompress((root / 'backend/tests/fixtures/cefet-754-2026-attachment.html.gz').read_bytes()).decode()
        self.assertIn('Processo Seletivo Simplificado para a seleção de professor substituto', article)
        self.assertIn('edital-754-2026_assinado/', index)
        self.assertIn('Edital-754-2026_Assinado.pdf', attachment)

    def test_almg_operative_excerpt_identifies_computing_specialties_and_opening(self):
        import json
        root = Path(__file__).resolve().parents[2]
        capture = json.loads((root / 'docs/verification/ingestion-v2-c12-almg-homologation.json').read_text())
        quote = capture['passage']
        self.assertEqual(hashlib.sha256(quote.encode()).hexdigest(), capture['passage_sha256'])
        for text in ('homologou', '204', '205', '1/2022'):
            self.assertIn(text, quote)

    def test_anpd_article_is_primary_evidence_with_a_pre_fixture_publication(self):
        import gzip
        root = Path(__file__).resolve().parents[2]
        html = gzip.decompress((root / 'backend/tests/fixtures/anpd-authorization-2026.html.gz').read_bytes()).decode()
        self.assertIn('5.092/2026', html)
        self.assertIn('2026-06-24T18:22:30', html)

    def test_original_source_hash_is_checked_inside_compressed_artifacts(self):
        import json
        root = Path(__file__).resolve().parents[2]
        expected = json.loads((root / 'docs/verification/ingestion-v2-c12-expected.json').read_text())
        proof = next(item for case in expected['cases'] for item in case['evidence']
                     if item['artifact'].endswith('.gz') and 'source_sha256' in item)
        proof['source_sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            verify_artifacts(expected, root)
