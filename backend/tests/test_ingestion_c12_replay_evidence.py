"""Keep retained C12 replay observations and official inputs consistent with the gate."""
import json
from pathlib import Path
import unittest

from tools.compare_ingestion_coverage import compare

ROOT = Path(__file__).resolve().parents[2]
VERIFICATION = ROOT / 'docs/verification'


class C12ReplayEvidenceTest(unittest.TestCase):
    def test_observations_are_exact_retained_replay_receipts(self):
        observed = json.loads((VERIFICATION / 'ingestion-v2-c12-observed.json').read_text())
        count = 0
        for case in observed['cases']:
            if 'observation_artifact' not in case:
                continue
            receipt = json.loads((ROOT / case['observation_artifact']).read_text())
            self.assertEqual({k: v for k, v in case.items() if k != 'observation_artifact'}, receipt)
            self.assertIn(receipt['transport_scope'], (
                'synthetic_registry_and_listing_retained_official_content',
                'synthetic_registry_and_listing_excerpt_from_official_pdf'))
            count += 1
        self.assertEqual(count, 9)

    def test_unknown_absences_cannot_be_credited_as_verified_exclusions(self):
        expected = json.loads((VERIFICATION / 'ingestion-v2-c12-expected.json').read_text())
        observed = json.loads((VERIFICATION / 'ingestion-v2-c12-observed.json').read_text())
        result = compare(expected, observed)
        for case in observed['cases']:
            if case.get('stage') == 'unknown':
                self.assertNotIn(case['id'], result['verified_cases'])
                self.assertIn(case['id'], result['not_verified_end_to_end'])
        retained = json.loads((VERIFICATION / 'ingestion-v2-c12-result.json').read_text())
        self.assertEqual(result, retained)

    def test_anpd_replay_uses_the_literal_official_inventory_summary(self):
        cases = json.loads((VERIFICATION / 'ingestion-v2-c12-replay-inputs.json').read_text())
        case = next(item for item in cases if item['id'] == 'anpd-authorization-2026')
        inventory = json.loads((VERIFICATION / 'ingestion-v2-c12-anpd-issuer-index.json').read_text())
        self.assertTrue(any(case['title'] == item['title'] and case['excerpt'] == item['summary']
                            for item in inventory['records']))
        self.assertNotIn('Fica autorizada', case['excerpt'])
