"""Check a known official gazette page using its original PDF and CPU stages."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

from app.document_quality import page_quality
from app.ingestion_acts import advance_acts
from app.ingestion_admission import admission_decision
from app.ingestion_events import extract_official_events
from app.notice_details import notice_identifier


SAMPLE_SHA256 = '69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936'


@unittest.skipUnless(os.environ.get('DENTRO_OFFICIAL_TCE_PDF'), 'official PDF path not provided')
class OfficialTcePageTest(unittest.TestCase):
    def stage(self, path, stage, number=22):
        result = subprocess.run([sys.executable, '-m', 'app.ingestion_cpu', str(path), stage, str(number), '1'],
                                check=True, capture_output=True, text=True, timeout=120)
        packets = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual((packets[0]['total_pages'], packets[0]['first_page']), (69, number))
        self.assertEqual(packets[1]['page'], number)
        return packets[1]

    def test_original_opening_page_recovers_without_crossing_prior_act(self):
        path = Path(os.environ['DENTRO_OFFICIAL_TCE_PDF'])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), SAMPLE_SHA256)
        native = self.stage(path, 'native')
        native_check = page_quality(native, 'native')
        self.assertFalse(native_check['accepted'])
        layout = self.stage(path, 'layout')
        layout_check = page_quality(layout, 'layout', native)
        self.assertFalse(layout_check['accepted'])
        ocr = self.stage(path, 'ocr')
        ocr_check = page_quality(ocr, 'ocr', native)
        self.assertTrue(ocr_check['accepted'], ocr_check)
        self.assertEqual(notice_identifier({'pages': [ocr]}), '1/2025')
        page = {**ocr, 'validation': ocr_check, '_page_stage': 'ocr'}
        # The recipe is a fixture for this archived evidence, not a publisher-wide completeness claim.
        boundary = {'start_pattern': r'^EDITAL\s+N[º°]\s*(?P<id>\d+)\s*[-–]\s*(?P<issuer>TCE/MG)'}
        result = advance_acts({'open': None}, [page], boundary, at_end=False)
        opening = result['cursor']['open']
        self.assertIsNotNone(opening)
        self.assertEqual((opening['native_id'], opening['issuer'], opening['start']['page']), ('1', 'TCE/MG', 22))
        self.assertTrue(opening['has_concurso'])
        self.assertRegex(opening['excerpt'], re.compile(r'CI[EÊ]NCIA\s+DA\s+COMPUTA[ÇC][ÃA]O', re.I))
        self.assertNotIn('Além Paraíba', opening['excerpt'])
        self.assertEqual(opening['page_evidence']['22']['stage'], 'ocr')
        self.assertTrue(all(not act['boundary_confirmed'] for act in result['acts']))
        provisional = {'record_type': 'contest_candidate', 'title': opening['title'], 'excerpt': opening['excerpt'],
                       'unit_locator': {'start': opening['start']}, 'boundary_evidence': {'confirmed': False}}
        decision = admission_decision({'record': provisional, 'definition': {'config': {}},
                                       'publisher': {'kind': 'gazette', 'authority_evidence': {}}})
        self.assertEqual(decision, {'action': 'inspect', 'reason': 'act_boundary_unconfirmed'})
        # One page alone cannot establish the end of a 40-page act or complete edition coverage.
        self.assertIsNotNone(result['cursor']['open'])


    def test_original_schedule_annex_has_cited_registration_dates(self):
        path = Path(os.environ['DENTRO_OFFICIAL_TCE_PDF'])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), SAMPLE_SHA256)
        page = self.stage(path, 'native', 67)
        page['validation'] = page_quality(page, 'native')
        self.assertTrue(page['validation']['accepted'])
        document = {'url': 'https://doc.tce.mg.gov.br/Home/ViewDiario/2025_09_09_Diario.pdf',
                    'sha256': SAMPLE_SHA256, 'pages': [page]}
        events = extract_official_events(document, [])
        values = {(item['type'], item['value']) for item in events}
        self.assertIn(('registration_opening', '2025-11-10T10:00:00-03:00'), values)
        self.assertIn(('registration_deadline', '2025-12-09T18:00:00-03:00'), values)
        self.assertTrue(all(item['evidence'][0]['page'] == 67 for item in events))
        # This standalone page check does not prove ownership of the annex by the act.


if __name__ == '__main__':
    unittest.main()
