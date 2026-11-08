"""Reproduce an authorization and its referenced official opening in an isolated catalog."""
import base64
import gzip
import hashlib
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from app.catalog_projection import dispatch_catalog
from app.ingestion_authority import publisher_scope
from app.ingestion_projection import dispatch_workspace_projections
from app.ingestion_registry import validate_reader_result
from app.ingestion_routes import set_route
from app.ingestion_storage import transaction
from app.worker import process_job
from test_ingestion_integrated_release import IntegratedReleaseAssertions
from replay_c12_remaining import FrozenAsOf
import test_ingestion_contracts as contracts

ROOT = Path(__file__).resolve().parents[1]


class AllocationReplay(IntegratedReleaseAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository

    def runTest(self):
        capture = json.loads((ROOT / 'docs/verification/ingestion-v2-cgu-opening-canary.json').read_text())['requests'][0]
        pdf = gzip.decompress(base64.b64decode(capture['body']))
        self.assertEqual(hashlib.sha256(pdf).hexdigest(),capture['sha256'])
        entry = self.registry.get(self.source)
        geo = {'jurisdiction':'federal','state':None,'municipality_id':None}
        entry.update(jurisdiction='federal',branch='executive',geography=geo)
        entry['definition'].update(jurisdiction='federal',branch='executive',geography=geo,role='authorization')
        institution = 'Controladoria-Geral da União'
        entry['authority_review'].update(verified_institution=institution,verified_scope=publisher_scope(entry))
        self.registry.revise(entry,entry['revision'],'isolated CGU allocation replay')
        with transaction(self.repo) as db:
            validate_reader_result(db,self.registry.get(self.source),{'status':'sample_validated','enumeration_verified':True})
        (Path(self.folder.name)/'ibge/states.json').write_text(json.dumps({'fetched_at':time.time(),
            'items':[{'id':31,'sigla':'MG','nome':'Minas Gerais'}]}))
        with patch('app.ingestion_projection.datetime',FrozenAsOf), patch('app.lifecycle.datetime',FrozenAsOf):
            self.main.update_region_preferences(self.main.RegionPreferences(scopes=['federal'],branches=['executive'],
                states=[{'code':'MG','cities':[]}]),self.request)
            self.assertEqual(self.run_job(['research']),'succeeded')
            from app.collection import configured_targets
            source, = configured_targets(self.repo,self.owner)
            set_route(self.repo,'source:'+source['id'],'v2',0,{'reason':'isolated allocation replay'})
            authorization = self.record('authorization',title='PORTARIA MGI Nº 5.093, DE 22 DE JUNHO DE 2026',
                institution=institution,excerpt='Autoriza a realização de concurso público para provimento de cargos do quadro de pessoal da Controladoria-Geral da União.',
                published_at='2026-06-24',original_published_at=None)
            self.enumerate(source,[authorization])
            self.publish(source)
            opening = self.record('opening','1/2026',title='Concurso público — Edital 1/2026',institution=institution,
                excerpt='Concurso público para provimento de cargos de Auditor Federal de Finanças e Controle.',
                document_url=capture['url'],published_at='2026-10-14',original_published_at='2026-10-09')
            self.enumerate(source,[authorization,opening],token='2026-11-06T12:03:00-03:00')
            self.process_pdfs({capture['url']:pdf})
            dispatch_workspace_projections(self.repo,{source['id']})
            while (job:=self.queue.claim(['ingestion_project'])) is not None:
                self.assertEqual(process_job(self.repo,self.queue,job,self.snapshot),'workspace_projected')
            dispatch_catalog(self.repo,self.snapshot,int(time.time())+60)
            if (job:=self.queue.claim(['catalog_publish'])) is not None:
                self.assertEqual(process_job(self.repo,self.queue,job,self.snapshot),'succeeded')
            items = self.main.catalog(self.request)['items']
            with self.repo.connection() as db:
                rows = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM contest_workspaces')]
                links = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM authorization_editions')]
            output = {'transport_scope':'synthetic_registry_and_listing_original_official_pdf',
                'source_sha256':capture['sha256'], 'workspaces':[{k:row.get(k) for k in
                    ('id','kind','notice_id','authorization_reference','allocation_complete','catalog_decision')} for row in rows],
                'authorization_links':links,'active_items':[{'id':item['id'],'stage':item['lifecycle']['stage'],
                    'role_status':item.get('role_status')} for item in items]}
            Path('/out/cgu-allocation.json').write_text(json.dumps(output,ensure_ascii=False,indent=2))
            self.assertTrue(links, 'The official edital reference must be linked to the authorization')
            self.assertFalse(any(item['lifecycle']['stage']=='authorized' for item in items),
                             'The fully allocated authorization must not remain an active opportunity')


if __name__ == '__main__':
    result = unittest.TextTestRunner().run(unittest.TestSuite([AllocationReplay()]))
    raise SystemExit(0 if result.wasSuccessful() else 1)
