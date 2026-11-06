"""Replay one official CEFET edition through actual CPU ingestion and publication."""
import base64
import gzip
import hashlib
import json
import os
import unittest
from pathlib import Path

from app.catalog_projection import catalog_items
from app.worker import process_job
from test_ingestion_cefet_canary import CefetCanarySqliteTest
from test_ingestion_integrated_release import IntegratedReleaseAssertions
from test_ingestion_menu_heads import MenuHeadSqliteTest
import test_ingestion_contracts as contracts


class CefetEndToEndTest(CefetCanarySqliteTest):
    fixture = MenuHeadSqliteTest.fixture
    native_pipeline = MenuHeadSqliteTest.native_pipeline
    process_pdfs = IntegratedReleaseAssertions.process_pdfs

    def test_official_edition_reaches_discovery_api_with_cited_it_role(self):
        outcome, evidence, context = self.native_pipeline()
        self.assertEqual(outcome, 'inspection_verified')
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            if job['payload']['record_key'] == context['record_key']:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'admitted')
                break
        else:
            self.fail('The verified edition was not admitted')
        receipt_path = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-cefet-opening-canary.json'
        receipt = json.loads(receipt_path.read_text())
        pdf = gzip.decompress(base64.b64decode(receipt['body']))
        self.assertEqual(hashlib.sha256(pdf).hexdigest(), receipt['sha256'])
        self.process_pdfs({receipt['requested_url']: pdf})
        with self.repo.connection() as db:
            workspaces = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM contest_workspaces')]
            facts = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM ingestion_page_facts')]
        self.assertEqual(len(workspaces), 1)
        self.assertTrue(any('INFORMÁTICA' in role['title'].upper()
                            for fact in facts for role in fact['roles']))
        from app.ingestion_projection import dispatch_workspace_projections
        source_id = workspaces[0]['identity_evidence']['source_id']
        dispatch_workspace_projections(self.repo, {source_id})
        while (job := self.queue.claim(['ingestion_project'])) is not None:
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
        self.assertEqual(catalog_items(self.repo), [])
        self.main.update_region_preferences(self.main.RegionPreferences(
            scopes=['federal'], branches=['executive'], states=[{'code': 'AA', 'cities': []}]), self.request)
        items = self.main.discoveries(self.request)['items']
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item['catalog_decision']['inclusion'], 'preliminary')
        self.assertIn('original_publication_date', item['catalog_decision']['unknown_fields'])
        self.assertTrue(any('INFORMÁTICA' in role['title'].upper() for role in item['facts']['roles']))
        details = self.main.discovery_details(item['id'], self.request)
        self.assertTrue(any(document['url'] == receipt['requested_url'] for document in details['documents']))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class CefetEndToEndPostgresTest(CefetEndToEndTest):
    repository = contracts.IngestionPostgresTest.repository
