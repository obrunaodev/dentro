"""Replay an official PDF-derived candidate through isolated admission and authenticated catalog."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from app.collection import configured_targets
from app.ingestion_authority import publisher_scope
from app.ingestion_registry import validate_reader_result
from app.ingestion_routes import set_route
from app.ingestion_storage import transaction
from app.pdf_text import native_pdf_page
from test_ingestion_integrated_release import IntegratedReleaseAssertions
import test_ingestion_contracts as contracts

ROOT = Path(__file__).resolve().parents[1]


class ExcludedCaseReplay(IntegratedReleaseAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository
    case_data = None

    def runTest(self):
        case = self.case_data
        body = gzip.decompress((ROOT / case['fixture']).read_bytes())
        self.assertEqual(hashlib.sha256(body).hexdigest(), case['source_sha256'])
        with tempfile.NamedTemporaryFile(suffix='.pdf') as pdf:
            pdf.write(body)
            pdf.flush()
            page = native_pdf_page(pdf.name, 1)
        self.assertIn(case['expected_heading'], page['text'])
        entry = self.registry.get(self.source)
        geo = {'jurisdiction':'federal', 'state':None, 'municipality_id':None}
        entry.update(jurisdiction='federal', branch='executive', geography=geo)
        entry['definition'].update(jurisdiction='federal', branch='executive', geography=geo, role='institution')
        entry['authority_review'].update(verified_institution=case['institution'], verified_scope=publisher_scope(entry))
        self.registry.revise(entry, entry['revision'], 'isolated excluded candidate replay')
        with transaction(self.repo) as db:
            validate_reader_result(db, self.registry.get(self.source), {'status':'sample_validated','enumeration_verified':True})
        (Path(self.folder.name) / 'ibge/states.json').write_text(json.dumps({
            'fetched_at':time.time(), 'items':[{'id':31,'sigla':'MG','nome':'Minas Gerais'}]}))
        self.main.update_region_preferences(self.main.RegionPreferences(scopes=['federal'], branches=['executive'],
            states=[{'code':'MG','cities':[]}]), self.request)
        self.assertEqual(self.run_job(['research']), 'succeeded')
        source, = configured_targets(self.repo, self.owner)
        set_route(self.repo, 'source:' + source['id'], 'v2', 0, {'reason':'isolated exclusion replay'})
        record = self.record(case['id'], case['notice_id'], title=case['title'], institution=case['institution'],
            excerpt=page['text'], published_at=case['published_at'], original_published_at=None)
        with patch('app.ingestion_projection.datetime', __import__('replay_c12_remaining').FrozenAsOf):
            self.enumerate(source, [record])
            items = self.main.catalog(self.request)['items']
        with self.repo.connection() as db:
            row = db.execute('SELECT outcome,workspace_id FROM discovery_records').fetchone()
            workspaces = db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0]
        result = {'id':case['id'], 'active':bool(items), 'api_checked':True,
            'last_successful_stage':'authenticated_api', 'admission_reason':row['outcome'],
            'workspace_created':row['workspace_id'] is not None, 'workspace_count':workspaces,
            'source_sha256':case['source_sha256'], 'source_page':1,
            'transport_scope':'synthetic_registry_and_listing_excerpt_from_official_pdf',
            'note':'Synthetic listing contains text independently extracted from the official PDF; live source-to-PDF discovery is not tested.'}
        Path('/out/' + case['id'] + '.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
        self.assertEqual(row['outcome'],case['admission_reason'])
        self.assertIsNone(row['workspace_id'])
        self.assertEqual(workspaces,0)
        self.assertEqual(items,[])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case')
    args = parser.parse_args()
    cases = json.loads((ROOT / 'docs/verification/ingestion-v2-c12-exclusion-inputs.json').read_text())
    ExcludedCaseReplay.case_data = next(case for case in cases if case['id'] == args.case)
    outcome = unittest.TextTestRunner().run(unittest.TestSuite([ExcludedCaseReplay()]))
    raise SystemExit(0 if outcome.wasSuccessful() else 1)
