"""Replay the independently captured IFMG PDF through CPU facts and the authenticated catalog."""
import gzip
import os
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from datetime import datetime

from app.ingestion_authority import publisher_scope
from app.ingestion_registry import validate_reader_result
from app.ingestion_storage import transaction
from app.ingestion_projection import dispatch_workspace_projections
from app.catalog_projection import dispatch_catalog
from app.worker import process_job
import time
from test_ingestion_integrated_release import IntegratedReleaseAssertions
import test_ingestion_contracts as contracts


class AsOf(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromisoformat('2026-11-06T12:00:00-03:00').astimezone(tz)


class IfmgReplayTest(IntegratedReleaseAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository

    def runTest(self):
        root = Path(__file__).resolve().parents[1]
        receipt = json.loads((root / 'docs/verification/ingestion-v2-phase-four-ifmg-pdf.json').read_text())
        pdf = gzip.decompress((root / 'backend/tests/fixtures/ifmg-1077-2026.pdf.gz').read_bytes())
        self.assertEqual(hashlib.sha256(pdf).hexdigest(), receipt['sha256'])
        institution = 'Instituto Federal de Educação Ciência e Tecnologia de Minas Gerais'
        entry = self.registry.get(self.source)
        entry['geography']['state'] = 'MG'
        entry['definition']['geography']['state'] = 'MG'
        entry['authority_review'].update(verified_institution=institution, verified_scope=publisher_scope(entry))
        self.registry.revise(entry, entry['revision'], 'isolated IFMG PDF replay authority')
        with transaction(self.repo) as db:
            municipalities = json.loads((root / 'backend/reference_data/official_sources.json').read_text())['municipalities']
            db.executemany('INSERT INTO registry_territories VALUES (?,?,?,?) ON CONFLICT(id) DO NOTHING',
                [(str(city['id']), 'municipal', city['state'], json.dumps(city))
                 for city in municipalities if city['state'] == 'MG'])
            db.execute('UPDATE registry_territories SET state=?,payload=? WHERE kind=?',
                       ('MG', json.dumps({'id': 31, 'sigla': 'MG', 'nome': 'Minas Gerais'}), 'state'))
            validate_reader_result(db, self.registry.get(self.source),
                {'status': 'sample_validated', 'enumeration_verified': True})
        cache = Path(self.folder.name) / 'ibge/states.json'
        cache.write_text(json.dumps({'fetched_at': time.time(),
            'items': [{'id': 31, 'sigla': 'MG', 'nome': 'Minas Gerais'}]}))
        with patch('app.ingestion_projection.datetime', AsOf), patch('app.lifecycle.datetime', AsOf):
            source = self.select(state_code='MG', state_name='Minas Gerais')
            self.enumerate(source, [self.record('ifmg-1077', '1077/2026', institution=institution,
                published_at='2026-10-07', original_published_at='2026-10-07', document_url=receipt['url'])])
            self.process_pdfs({receipt['url']: pdf})
            for _ in range(64):
                job = self.queue.claim(['ingestion_reconcile', 'ingestion_layout', 'ingestion_facts'])
                if job is None:
                    break
                outcome = process_job(self.repo, self.queue, job, self.snapshot)
                self.assertNotIn(outcome, ('retry','dead','failed'), self.queue.get(job['job_key'])['last_error'])
                if outcome == 'facts_complete':
                    with self.repo.connection() as db:
                        retained = db.execute('SELECT fact.payload FROM ingestion_page_facts fact JOIN contest_resources owned '
                            'ON owned.id=fact.association_id AND owned.desired_generation=fact.generation').fetchall()
                    if any(json.loads(row['payload'])['roles'] for row in retained):
                        break
            else:
                self.fail('Semantic fallback exceeded its bounded worker turns')
            dispatch_workspace_projections(self.repo, {source['id']})
            while (job := self.queue.claim(['ingestion_project'])) is not None:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
            with self.repo.connection() as db:
                payload = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
                report = {'id': 'ifmg-1077-2026', 'as_of': '2026-11-06T12:00:00-03:00',
                    'last_successful_stage': 'documents', 'last_completed_stage': 'cpu_facts',
                    'blocked_at': 'cpu_facts', 'transport_scope': 'synthetic_registry_and_listing_original_official_pdf',
                    'decision': payload['catalog_decision'],
                    'roles': [{k: role.get(k) for k in ('title','is_it','regime','workplaces')} for role in payload['facts']['roles']],
                    'events': [{k: event.get(k) for k in ('type','value','scope')} for event in payload['facts']['events']],
                    'native_pages': db.execute("SELECT COUNT(*) FROM document_page_versions WHERE stage='native'").fetchone()[0],
                    'accepted_pages': len({row['page'] for row in db.execute('SELECT page,validation FROM document_page_versions').fetchall()
                                           if json.loads(row['validation'])['accepted']}),
                    'layout_pages': [row['page'] for row in db.execute("SELECT page FROM document_page_versions WHERE stage='layout' ORDER BY page").fetchall()]}
            Path('/tmp/c12-ifmg-stage.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
            dispatch_catalog(self.repo, self.snapshot, int(time.time())+60)
            if (job := self.queue.claim(['catalog_publish'])) is not None:
                self.assertEqual(process_job(self.repo,self.queue,job,self.snapshot), 'succeeded')
            items = self.main.catalog(self.request)['items']
            if items:
                report.update(last_successful_stage='authenticated_api', blocked_at=None)
            report.update(active=bool(items), api_checked=True,
                          stage=items[0]['lifecycle']['stage'] if items else None,
                          registration_closes_at=items[0]['lifecycle']['registration_closes_at'] if items else None)
            Path('/tmp/c12-ifmg-stage.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
            self.assertEqual(len(items), 1, 'IFMG must reach the active authenticated API')
            self.assertEqual(items[0]['details']['notice_id'], '1077/2026')
            self.assertEqual(items[0]['lifecycle']['stage'], 'registration_open')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--postgres', action='store_true')
    args = parser.parse_args()
    if args.postgres:
        if not os.environ.get('DENTRO_TEST_DATABASE_URL'):
            parser.error('--postgres requires an isolated DENTRO_TEST_DATABASE_URL')
        class PostgresIfmgReplayTest(IfmgReplayTest):
            repository = contracts.IngestionPostgresTest.repository
        case = PostgresIfmgReplayTest()
    else:
        case = IfmgReplayTest()
    suite = unittest.TestSuite([case])
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
