"""Replay selected retained official case documents through isolated ingestion and the catalog API."""
import argparse
import base64
from datetime import datetime
import gzip
import hashlib
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from app.catalog_projection import dispatch_catalog
from app.collection import configured_targets
from app.ingestion_projection import dispatch_workspace_projections
from app.ingestion_registry import validate_reader_result
from app.ingestion_routes import set_route
from app.ingestion_storage import transaction
from app.ingestion_authority import publisher_scope
from app.worker import process_job
from test_ingestion_integrated_release import IntegratedReleaseAssertions
import test_ingestion_contracts as contracts

ROOT = Path(__file__).resolve().parents[1]


class FrozenAsOf(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromisoformat('2026-11-06T12:00:00-03:00').astimezone(tz)


class OfficialCaseReplay(IntegratedReleaseAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository
    case_data = None

    def runTest(self):
        case = self.case_data
        entry = self.registry.get(self.source)
        geography = {'jurisdiction':case['jurisdiction'],'state':'MG' if case['jurisdiction']=='state' else None,
                     'municipality_id':None}
        entry.update(jurisdiction=case['jurisdiction'],branch=case['branch'],geography=geography)
        entry['definition'].update(jurisdiction=case['jurisdiction'],branch=case['branch'],geography=geography,
                                   role='authorization' if case['kind']=='authorization' else 'institution')
        entry['authority_review'].update(verified_institution=case['institution'],verified_scope=publisher_scope(entry))
        self.registry.revise(entry,entry['revision'],'isolated official-case processing replay')
        with transaction(self.repo) as db:
            validate_reader_result(db,self.registry.get(self.source),
                {'status':'sample_validated','enumeration_verified':True})
        (Path(self.folder.name)/'ibge/states.json').write_text(json.dumps({
            'fetched_at':time.time(),'items':[{'id':31,'sigla':'MG','nome':'Minas Gerais'}]}))
        with patch('app.ingestion_projection.datetime',FrozenAsOf), patch('app.lifecycle.datetime',FrozenAsOf):
            self.main.update_region_preferences(self.main.RegionPreferences(
                scopes=[case['jurisdiction']],branches=[case['branch']],states=[{'code':'MG','cities':[]}]),self.request)
            self.assertEqual(self.run_job(['research']),'succeeded')
            source, = configured_targets(self.repo,self.owner)
            set_route(self.repo,'source:'+source['id'],'v2',0,{'reason':'isolated C12 replay'})
            record=self.record(case['id'],case.get('notice_id','01/2026'),title=case['title'],
                institution=case['institution'],excerpt=case['excerpt'],published_at=case['published_at'],
                original_published_at=None if case['kind']=='authorization' else case.get('original_published_at',case['published_at']))
            documents={}
            if 'pdf_capture' in case:
                capture=json.loads((ROOT/case['pdf_capture']).read_text())
                capture=capture['requests'][0] if 'requests' in capture else capture
                body=gzip.decompress(base64.b64decode(capture['body']))
                self.assertEqual(hashlib.sha256(body).hexdigest(),capture['sha256'])
                record['document_url']=capture['url']
                documents[capture['url']]=body
            self.enumerate(source,[record])
            if documents:
                self.process_pdfs(documents)
            if documents:
                for _ in range(64):
                    job = self.queue.claim(['ingestion_reconcile', 'ingestion_layout', 'ingestion_ocr', 'ingestion_facts'])
                    if job is None:
                        break
                    outcome = process_job(self.repo, self.queue, job, self.snapshot)
                    self.assertNotIn(outcome, ('retry', 'dead', 'failed'), self.queue.get(job['job_key'])['last_error'])
                else:
                    self.fail('PDF processing exceeded 64 bounded worker turns')
            dispatch_workspace_projections(self.repo,{source['id']})
            while (job:=self.queue.claim(['ingestion_project'])) is not None:
                self.assertEqual(process_job(self.repo,self.queue,job,self.snapshot),'workspace_projected')
            dispatch_catalog(self.repo,self.snapshot,int(time.time())+60)
            if (job:=self.queue.claim(['catalog_publish'])) is not None:
                self.assertEqual(process_job(self.repo,self.queue,job,self.snapshot),'succeeded')
            items=self.main.catalog(self.request)['items']
            with self.repo.connection() as db:
                workspace=json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            with self.repo.connection() as db:
                pages = [{'page':row['page'], 'stage':row['stage'], 'validation':json.loads(row['validation']),
                          'text':json.loads(row['payload']).get('text', '')}
                         for row in db.execute('SELECT page,stage,payload,validation FROM document_page_versions')]
            Path('/out/'+case['id']+'-pages.json').write_text(json.dumps(pages, ensure_ascii=False, indent=2))
            observation={'id':case['id'],'active':bool(items),'api_checked':True,
                'last_successful_stage':'authenticated_api','transport_scope':'synthetic_registry_and_listing_retained_official_content',
                'stage':workspace['catalog_decision']['stage'],'decision':workspace['catalog_decision'],
                'workspace_kind':workspace['kind'],'identity_state':workspace['identity_state'],
                'authorization_reference':workspace.get('authorization_reference'),
                'role_status':items[0]['role_status'] if items else None}
            if workspace['catalog_decision']['inclusion']=='preliminary':
                observation['last_successful_stage']='documents' if documents else 'discovery'
            Path('/out/'+case['id']+'.json').write_text(json.dumps(observation,ensure_ascii=False,indent=2))
            self.assertEqual(observation['active'],case['expected_active'])
            self.assertEqual(observation['stage'],case['expected_stage'])
            if case['kind']=='authorization':
                self.assertEqual(observation['role_status'],'unconfirmed')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case')
    parser.add_argument('--postgres',action='store_true')
    args=parser.parse_args()
    cases=json.loads((ROOT/'docs/verification/ingestion-v2-c12-replay-inputs.json').read_text())
    OfficialCaseReplay.case_data=next(case for case in cases if case['id']==args.case)
    if args.postgres:
        if not os.environ.get('DENTRO_TEST_DATABASE_URL'):
            parser.error('--postgres requires an isolated test database')
        OfficialCaseReplay.repository=contracts.IngestionPostgresTest.repository
    result=unittest.TextTestRunner(verbosity=1).run(unittest.TestSuite([OfficialCaseReplay()]))
    raise SystemExit(0 if result.wasSuccessful() else 1)
