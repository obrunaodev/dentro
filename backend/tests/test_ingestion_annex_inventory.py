"""Exercise detached PDF annex indexing and parent-qualified grants on real databases."""
import io
import hashlib
import json
import os
import unittest
from unittest.mock import patch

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
    def run_turn(self):
        from app.ingestion_gazette import schedule_edition
        from app.ingestion_gazette_cpu import index_edition_cpu
        schedule_edition(self.repo,self.index)
        job=self.queue.claim(['ingestion_gazette'],lease_seconds=150)
        result=index_edition_cpu(self.repo,job)
        with self.repo.connection() as db:
            row=db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?',(self.index,)).fetchone()
        return result,row['state'],json.loads(row['payload'])

    def prepare_annex(self, after_batch=False):
        boundary={'start_pattern':r'^BEGIN (?P<id>\d+/\d{4}) (?P<issuer>[^\n]+)$',
                  'annex_start_pattern':r'^Anexo:\s*(?P<label>.+)$','section_end_pattern':r'^END SECTION$'}
        pages=[['BEGIN 01/2026 Instituto Um','Concurso publico para provimento de cargos de Analista.',
                       'Edital 01/2026 com requisitos detalhados em documento oficial.','Ver Anexo: '+LABEL],
                      ['BEGIN 99/2026 Orgao B','Outro assunto administrativo suficientemente comprido para leitura segura.','END SECTION'],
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

    def test_separate_annex_reconciles_and_exposes_only_its_own_pages(self):
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_units import isolated_act_pages
        from app.ingestion_facts import extract_page_facts
        self.prepare_annex()
        self.run_turn()
        admit_record(self.repo,self.queue.claim(['ingestion_admission']))
        _,grant=self.annex_target()
        for _ in range(2):
            job=self.queue.claim(['ingestion_reconcile'])
            self.assertIsNotNone(job)
            self.assertEqual(reconcile_pdf(self.repo,job).outcome,'succeeded')
        with transaction(self.repo) as db:
            row=db.execute('SELECT * FROM contest_resources WHERE unit_key=?',(grant['unit_key'],)).fetchone()
            result=json.loads(row['result'])
            owned=isolated_act_pages(db,row['id'],row['applied_generation'],result['digest'])
            self.assertEqual([page['page'] for page in owned],[3,4])
            self.assertTrue(owned[0]['text'].startswith('Anexo:'))
            self.assertNotIn('Orgao B',' '.join(page['text'] for page in owned))
            association_id=row['id']
        for _ in range(4):
            job=self.queue.claim(['ingestion_facts'])
            if job is None:break
            extract_page_facts(self.repo,job)
        with transaction(self.repo) as db:
            pages=db.execute('SELECT page FROM ingestion_page_facts WHERE association_id=? ORDER BY page',(association_id,)).fetchall()
            self.assertEqual([item['page'] for item in pages],[3,4])
            db.execute("UPDATE gazette_index_acts SET state='unresolved' WHERE index_id=? AND unit_key=?",(self.index,grant['unit_key']))
        with transaction(self.repo) as db:
            with self.assertRaises(RouteChanged):
                isolated_act_pages(db,association_id,row['applied_generation'],result['digest'])

    def seed_native_cache(self):
        from app.ingestion_page_cache import obtain_native_batch,retain_native_batch
        with self.repo.connection() as db:
            edition=json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?',(self.index,)).fetchone()[0])
        batch=obtain_native_batch(self.repo,edition['document'],1,8,120)
        with transaction(self.repo) as db:retain_native_batch(db,edition['document']['sha256'],batch)

    def test_annex_cache_hit_launches_no_process_and_keeps_truthful_receipt(self):
        from app.ingestion_gazette import register_edition
        self.prepare_annex()
        self.assertEqual(self.run_turn()[1],'complete')
        self.index=register_edition(self.repo,self.source,self.record['record_key'],self.resource,1,'annex:cache-peer')
        with patch('app.ingestion_gazette_execution.run_controlled_process',side_effect=AssertionError('Cache must not launch a process')):
            self.assertEqual(self.run_turn()[1],'complete')
        with self.repo.connection() as db:
            receipts=[json.loads(row[0]) for row in db.execute('SELECT process_receipt FROM processing_turns')]
            self.assertEqual(len(receipts),2)
            self.assertEqual(sum(item.get('process_started') is False for item in receipts),1)
            self.assertTrue(all(item['confirmed_exit'] for item in receipts))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_pdf_link_pages').fetchone()[0],4)

    def test_native_cache_without_links_runs_one_supervised_metadata_only_child(self):
        from app.ingestion_controlled_process import run_controlled_process
        self.prepare_annex()
        self.seed_native_cache()
        with patch('app.ingestion_gazette_execution.run_controlled_process',wraps=run_controlled_process) as execute:
            self.assertEqual(self.run_turn()[1],'complete')
            self.assertEqual(execute.call_count,1)
            self.assertEqual(execute.call_args.args[-1][-1],'[]')
        with self.repo.connection() as db:
            receipt=json.loads(db.execute('SELECT process_receipt FROM processing_turns').fetchone()[0])
            self.assertTrue(receipt['confirmed_exit'])
            self.assertIsNot(receipt.get('process_started'),False)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_pdf_link_pages').fetchone()[0],4)

    def test_metadata_failure_exhausts_retry_without_advancing_or_caching(self):
        from app.ingestion_gazette import schedule_edition
        from app.ingestion_gazette_cpu import index_edition_cpu
        from app.pdf_text import ExtractionError
        self.prepare_annex()
        self.seed_native_cache()
        schedule_edition(self.repo,self.index)
        job=self.queue.claim(['ingestion_gazette'],lease_seconds=150)
        job['max_attempts']=1
        with patch('app.ingestion_gazette_execution.run_controlled_process',side_effect=ExtractionError('metadata timeout')):
            self.assertEqual(index_edition_cpu(self.repo,job).outcome,'blocked')
        with self.repo.connection() as db:
            row=db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?',(self.index,)).fetchone()
            self.assertEqual(row['state'],'blocked')
            self.assertEqual(json.loads(row['payload'])['cursor'],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_pdf_link_pages').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?',(job['id'],)).fetchone()[0],'dead')

    def test_current_ingress_keeps_metadata_out_of_text_candidates_and_waits_for_validation(self):
        self.prepare_annex()
        with patch.dict(os.environ,{'DENTRO_PAGE_VALIDATION_MODE':'current'}):
            self.assertEqual(self.run_turn()[1],'partial')
        with self.repo.connection() as db:
            candidates=db.execute('SELECT payload FROM page_validation_candidates').fetchall()
            self.assertTrue(candidates)
            self.assertTrue(all('_pdf_internal_links' not in json.loads(row['payload']) for row in candidates))
            versions=db.execute('SELECT payload FROM document_page_versions').fetchall()
            self.assertTrue(all('_pdf_internal_links' not in json.loads(row['payload']) for row in versions))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_pdf_link_pages').fetchone()[0],4)

    def test_metadata_cache_cannot_bypass_new_required_page_validation(self):
        from app.page_validation_ingress import prepare_cpu_validation,require_cpu_policy
        self.prepare_annex()
        self.run_turn()
        admit_record(self.repo,self.queue.claim(['ingestion_admission']))
        target,_=self.annex_target()
        with self.repo.connection() as db:
            digest=db.execute('SELECT digest FROM gazette_pdf_link_pages LIMIT 1').fetchone()[0]
        with patch.dict(os.environ,{'DENTRO_PAGE_VALIDATION_MODE':'current'}):runtime=prepare_cpu_validation()
        with transaction(self.repo) as db:require_cpu_policy(db,digest,runtime)
        with transaction(self.repo) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_decisions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_pdf_link_pages').fetchone()[0],4)
            with self.assertRaises(RouteChanged):require_resource_permission(db,target)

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
