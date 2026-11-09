"""Replay historical effective dates with explicit strict and later-knowledge modes."""
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from app.catalog_projection import dispatch_catalog
from app.ingestion_authority import publisher_scope
from app.ingestion_storage import transaction
from app.worker import process_job
from test_ingestion_c12_cross_source_workflow import CrossSourceAllocationTest
from test_ingestion_admission import AdmissionAssertions
from test_ingestion_integrated_release import IntegratedReleaseAssertions
from tools.replay_projection_clocks import replay_projection_clocks
import test_ingestion_contracts as contracts

ROOT = Path(__file__).resolve().parents[1]
DECISION_TIME = '2026-11-06T12:00:00-03:00'


class AllocationReplay(IntegratedReleaseAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository
    job = CrossSourceAllocationTest.job
    run_inspection_fetch = CrossSourceAllocationTest.run_inspection_fetch
    _prepare_official_allocation = CrossSourceAllocationTest._prepare_official_allocation
    _admit_authorization = CrossSourceAllocationTest._admit_authorization
    _drain_layout = CrossSourceAllocationTest._drain_layout

    def retain(self, *records):
        return AdmissionAssertions.retain(self, *records, checked_at=datetime.now(timezone.utc).isoformat())

    def runTest(self):
        entry = self.registry.get(self.source)
        geography = {'jurisdiction': 'federal', 'state': None, 'municipality_id': None}
        entry.update(jurisdiction='federal', branch='executive', geography=geography)
        entry['definition'].update(jurisdiction='federal', branch='executive', geography=geography)
        entry['authority_review']['verified_scope'] = publisher_scope(entry)
        self.registry.revise(entry, entry['revision'], 'isolated federal replay geography')
        title = 'PORTARIA MGI Nº 5.093, DE 22 DE JUNHO DE 2026'
        summary = ('Autoriza a realização de concurso público para provimento de cargos do quadro de pessoal '
                   'da Controladoria-Geral da União.')
        index_path = ROOT / 'backend/tests/fixtures/c12-outside-mgi-index.html.gz'
        index = gzip.decompress(index_path.read_bytes()).decode()
        self.assertIn(title, index)
        self.assertIn(summary, index)
        with patch('app.ingestion_projection.datetime', datetime):
            self._prepare_official_allocation(prepared=True, authorization_record={
                'title': title, 'excerpt': summary, 'published_at': '2026-06-24'})
            (Path(self.folder.name) / 'ibge/states.json').write_text(json.dumps({'fetched_at': time.time(),
                'items': [{'id': 31, 'sigla': 'MG', 'nome': 'Minas Gerais'}]}))
            self.main.update_region_preferences(self.main.RegionPreferences(scopes=['federal'], branches=['executive'],
                states=[{'code': 'MG', 'cities': []}]), self.request)
            self.assertEqual(self.run_job(['research']), 'succeeded')
            with self.repo.connection() as db:
                rows = db.execute('SELECT source_id,record_key,observed_at FROM authorization_quantity_claims ORDER BY source_id,record_key').fetchall()
                observed = [dict(row) for row in rows]
                sources = {self.source, 'authorization_fixture'}
            legal = datetime.fromisoformat(DECISION_TIME)
            knowledge = datetime.now(timezone.utc)
            strict = self.project_mode(sources, legal, legal)
            retrospective = self.project_mode(sources, legal, knowledge)
            current_clock = datetime.now(timezone.utc)
            current = self.project_mode(sources, current_clock, current_clock)
            with self.repo.connection() as db:
                unchanged = [dict(row) for row in db.execute('SELECT source_id,record_key,observed_at FROM authorization_quantity_claims ORDER BY source_id,record_key')]
            self.assertEqual(observed, unchanged, 'Replay must not rewrite evidence observation times')
            self.assertTrue(all(row['observed_at'] > legal.timestamp() for row in observed))
            with self.repo.connection() as db:
                listing_times = [row['checked_at'] for row in db.execute('SELECT checked_at FROM source_runs WHERE source_id IN (?,?)',
                    (self.source, 'authorization_fixture'))]
            self.assertTrue(listing_times)
            self.assertTrue(all(datetime.fromisoformat(value).timestamp() > legal.timestamp() for value in listing_times))
            self.assertTrue(any(item['id'] == self.authorization_id for item in strict))
            self.assertFalse(any(item['id'] == self.authorization_id for item in retrospective))
            output = {'decision_as_of': DECISION_TIME, 'knowledge_as_of': knowledge.isoformat(),
                'transport_scope': 'synthetic_registry_and_listing_original_official_ministry_agency_and_pdf',
                'strict_knowledge_cutoff': {'active_items': strict, 'quantity_available_at_cutoff': False,
                    'scope': 'Quantity-claim observation cutoff; not an independently captured historical snapshot'},
                'retrospective_later_knowledge': {'active_items': retrospective,
                    'interpretation': 'Historical effective-date reconstruction, not proof of pre-cutoff capture'},
                'current_clock_canary': {'as_of': current_clock.isoformat(), 'active_items': current},
                'observations_unchanged': True, 'claim_observations': observed, 'listing_observation_times': listing_times,
                'ministry_artifact_sha256': hashlib.sha256(index_path.read_bytes()).hexdigest(),
                'authorization_id': self.authorization_id, 'authenticated_api_checked': True}
            self.assertFalse(any(item['id'] == self.authorization_id for item in current))
            (Path(os.environ.get('DENTRO_REPLAY_OUTPUT', '/out')) / 'cgu-allocation.json').write_text(json.dumps(output, ensure_ascii=False, indent=2))

    def project_mode(self, sources, legal, knowledge):
        replay_projection_clocks(self.repo, self.queue, sources, legal, knowledge)
        dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 60)
        job = self.queue.claim(['catalog_publish'])
        self.assertIsNotNone(job)
        self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'succeeded')
        class DecisionClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromisoformat(legal.isoformat()).astimezone(tz)
        with patch('app.lifecycle.datetime', DecisionClock):
            items = self.main.catalog(self.request)['items']
        return [{'id': item['id'], 'stage': item['lifecycle']['stage'], 'role_status': item['role_status']}
                for item in items if item['id'] in self.cohort_ids()]

    def cohort_ids(self):
        with self.repo.connection() as db:
            return {row['id'] for row in db.execute('SELECT id,payload FROM contest_workspaces')
                    if json.loads(row['payload']).get('identity_evidence', {}).get('source_id')
                    in (self.source, 'authorization_fixture')}


if __name__ == '__main__':
    result = unittest.TextTestRunner().run(unittest.TestSuite([AllocationReplay()]))
    raise SystemExit(0 if result.wasSuccessful() else 1)
