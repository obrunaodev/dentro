"""Exercise detached PDF annex indexing and parent-qualified grants on real databases."""
import io
import hashlib
import json
import os
import unittest

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NameObject, NumberObject
from app.ingestion_admission import admit_record
from app.ingestion_permissions import require_resource_permission
from app.ingestion_routes import RouteChanged
from app.ingestion_storage import transaction
from test_ingestion_gazette import GazetteAssertions
import test_ingestion_contracts as contracts


LABEL='Anexos do Edital do Concurso Publico 01/2026'


def add_annex_link(body, target=2):
    writer=PdfWriter()
    writer.clone_document_from_reader(PdfReader(io.BytesIO(body)))
    link=DictionaryObject({NameObject('/Subtype'):NameObject('/Link'),
        NameObject('/Rect'):ArrayObject([FloatObject(v) for v in [40,704,580,720]]),
        NameObject('/Dest'):ArrayObject([writer.pages[target].indirect_reference,NameObject('/XYZ'),NumberObject(40),NumberObject(760),NumberObject(0)])})
    writer.pages[0][NameObject('/Annots')]=ArrayObject([writer._add_object(link)])
    out=io.BytesIO()
    writer.write(out)
    return out.getvalue()


class AnnexInventoryAssertions:
    prepare=GazetteAssertions.prepare
    run_turn=GazetteAssertions.run_turn

    def prepare_annex(self, after_batch=False):
        boundary={'start_pattern':r'^BEGIN (?P<id>\d+/\d{4}) (?P<issuer>[^\n]+)$',
                  'annex_start_pattern':r'^Anexo:\s*(?P<label>.+)$'}
        pages=[['BEGIN 01/2026 Instituto Um','Concurso publico para provimento de cargos de Analista.',
                       'Edital 01/2026 com requisitos detalhados em documento oficial.','Ver Anexo: '+LABEL],
                      ['BEGIN 99/2026 Orgao B','Outro assunto administrativo suficientemente comprido para leitura segura.'],
                      ['Anexo: '+LABEL,'Cronograma de inscricoes e provas em documento oficial.'],
                      ['Continuacao do anexo com as datas oficiais e demais regras do certame.']]
        if after_batch:
            pages[2:2]=[['Texto administrativo continuado com assuntos internos do departamento.'] for _ in range(6)]
        self.prepare(pages,boundary=boundary,pdf_transform=lambda body:add_annex_link(body,8 if after_batch else 2))

    def annex_target(self):
        with self.repo.connection() as db:
            rows=db.execute("SELECT * FROM ingestion_resource_grants WHERE active=1").fetchall()
            annex=next(row for row in rows if 'gazette_annex' in json.loads(row['payload'])['evidence'])
        proof=json.loads(annex['payload'])
        return {'context':{'ownership':'isolated_act','permission':{'workspace_id':annex['workspace_id'],
            'resource_key':annex['resource_key'],'unit_key':annex['unit_key']},'unit_locator':proof['evidence']['unit_locator']}},dict(annex)

    def test_annex_uses_parent_workspace_and_separate_unit_with_current_permission(self):
        self.prepare_annex()
        with self.repo.connection() as db:
            initial_workspaces=db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0]
        self.assertEqual(self.run_turn()[1],'complete')
        with self.repo.connection() as db:
            rows=db.execute("SELECT state,payload FROM gazette_index_acts WHERE index_id=?",(self.index,)).fetchall()
            acts=[json.loads(row['payload']) for row in rows]
            annex=next(act for act in acts if act.get('is_annex'))
            self.assertTrue(annex['boundary_confirmed'],annex)
            self.assertEqual(annex['annex_relationship']['parent_issuer'],'Instituto Um')
            unrelated=next(act for act in acts if act['issuer']=='Orgao B')
            self.assertNotIn('Cronograma',unrelated['excerpt'])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM discovery_records WHERE kind='contest_candidate'").fetchone()[0],1)
        self.assertEqual(admit_record(self.repo,self.queue.claim(['ingestion_admission'])).outcome,'admitted')
        target,grant=self.annex_target()
        with transaction(self.repo) as db:
            require_resource_permission(db,target)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0],initial_workspaces+1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants WHERE workspace_id=?',(grant['workspace_id'],)).fetchone()[0],2)
        with transaction(self.repo) as db:
            db.execute("UPDATE gazette_index_acts SET state='unresolved' WHERE index_id=? AND unit_key=?",(self.index,grant['unit_key']))
        with transaction(self.repo) as db:
            with self.assertRaises(RouteChanged):
                require_resource_permission(db,target)

    def test_late_annex_requeues_existing_parent_without_another_workspace(self):
        self.prepare_annex(after_batch=True)
        self.assertEqual(self.run_turn()[1],'ready')
        self.assertEqual(admit_record(self.repo,self.queue.claim(['ingestion_admission'])).outcome,'admitted')
        with self.repo.connection() as db:
            count=db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0]
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0],1)
        self.assertEqual(self.run_turn()[1],'complete')
        job=self.queue.claim(['ingestion_admission'])
        self.assertIsNotNone(job)
        self.assertEqual(admit_record(self.repo,job).outcome,'admitted')
        target,_=self.annex_target()
        with transaction(self.repo) as db:
            require_resource_permission(db,target)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0],count)

    def test_source_revocation_blocks_annex_permission(self):
        from app.source_registry import SourceRegistry
        self.prepare_annex()
        self.run_turn()
        admit_record(self.repo,self.queue.claim(['ingestion_admission']))
        target,_=self.annex_target()
        registry=SourceRegistry(self.repo)
        entry=registry.get(self.source)
        entry['authority_status']='rejected'
        registry.revise(entry,entry['revision'],'Revoked test publisher')
        with transaction(self.repo) as db:
            with self.assertRaises(RouteChanged):require_resource_permission(db,target)

    def test_replaced_pdf_cannot_reuse_old_annex_permission(self):
        from app.ingestion_resources import record_version
        from collectors.sources import archive_response
        from test_ingestion_gazette import edition_pdf
        self.prepare_annex()
        self.run_turn()
        admit_record(self.repo,self.queue.claim(['ingestion_admission']))
        target,_=self.annex_target()
        body=edition_pdf([['Replacement official edition with entirely different document content.']])
        digest=hashlib.sha256(body).hexdigest()
        key=archive_response('gazette_fixture',body,digest)
        record_version(self.repo,self.resource,{'url':self.record['url'],'sha256':digest,'archive_key':key,'media_type':'application/pdf'})
        with transaction(self.repo) as db:
            with self.assertRaises(RouteChanged):require_resource_permission(db,target)

    def test_changed_parent_proof_cannot_authorize_annex(self):
        self.prepare_annex()
        self.run_turn()
        admit_record(self.repo,self.queue.claim(['ingestion_admission']))
        target,grant=self.annex_target()
        with transaction(self.repo) as db:
            rows=db.execute('SELECT unit_key,payload FROM gazette_index_acts WHERE index_id=?',(self.index,)).fetchall()
            for row in rows:
                act=json.loads(row['payload'])
                if act.get('annex_references'):
                    act['pdf_links']={}
                    db.execute('UPDATE gazette_index_acts SET payload=? WHERE index_id=? AND unit_key=?',(json.dumps(act),self.index,row['unit_key']))
        with transaction(self.repo) as db:
            with self.assertRaises(RouteChanged):require_resource_permission(db,target)


class AnnexInventorySqlite(AnnexInventoryAssertions,unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class AnnexInventoryPostgres(AnnexInventoryAssertions,unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionPostgresTest.repository
