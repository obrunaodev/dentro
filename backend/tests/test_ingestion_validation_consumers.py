"""Exercise selected validation through gazette indexing, scoped text and chat fencing."""
from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
import json
import os
import unittest

import test_ingestion_contracts as contracts
import test_ingestion_gazette as gazette
import test_ingestion_units as units
import test_ingestion_facts as facts
import test_ingestion_validated_pages as selected
from app.ingestion_gazette import schedule_edition
from app.ingestion_gazette_cpu import index_edition_cpu
from app.ingestion_page_cache import obtain_native_batch, retain_native_batch
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_facts import extract_page_facts
from app.ingestion_workspace_text import owned_text_batch, workspace_chat_documents, workspace_documents_current
from app.ingestion_workspace_status import document_progress
from app.ingestion_routes import RouteChanged
from app.page_validation_store import retain_decision


class GazetteDecisionSQLite(unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository
    prepare=gazette.GazetteAssertions.prepare
    act=gazette.GazetteAssertions.act
    run_turn=gazette.GazetteAssertions.run_turn
    admit_all=units.UnitAssertions.admit_all

    def selected_edition(self, lines=None):
        self.prepare([self.act() if lines is None else lines])
        with self.repo.connection() as db:
            document=json.loads(db.execute('SELECT payload FROM resource_versions LIMIT 1').fetchone()[0])
        batch=obtain_native_batch(self.repo,document,1,1,20)
        with self.repo.connection() as db:
            retain_native_batch(db,document['sha256'],batch)
        return selected.select_pages(self.repo,[(1,'native')])

    def test_selected_page_flows_through_index_unit_and_facts(self):
        digest,policy,ids=self.selected_edition()
        schedule_edition(self.repo,self.index)
        result=index_edition_cpu(self.repo,self.queue.claim(['ingestion_gazette']))
        self.assertEqual(result.outcome,'complete')
        with self.repo.connection() as db:
            act=json.loads(db.execute('SELECT payload FROM gazette_index_acts').fetchone()[0])
            self.assertEqual(act['page_evidence']['1']['decision_id'],ids[1][1])
            self.assertEqual(db.execute('SELECT decision_id FROM gazette_page_validation_refs').fetchone()[0],ids[1][1])
        self.admit_all()
        self.assertEqual(reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile'])).outcome,'succeeded')
        self.assertEqual(extract_page_facts(self.repo,self.queue.claim(['ingestion_facts'])).outcome,'facts_complete')
        with self.repo.connection() as db:
            association=db.execute('SELECT * FROM contest_resources').fetchone()
            payload=json.loads(db.execute('SELECT payload FROM ingestion_page_facts').fetchone()[0])
            self.assertEqual(payload['page_validation']['decision_id'],ids[1][1])
        view=owned_text_batch(self.repo,association['workspace_id'],association['id'])
        self.assertEqual(view['pages'][0]['validation']['decision_id'],ids[1][1])
        self.assertTrue(view['document_complete'])
        with self.repo.connection() as db:
            replacement=retain_decision(db,ids[1][0],policy,
                [{'role':'recheck','ordinal':0,'kind':'candidate','id':ids[1][0]}],'accepted','rechecked',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=2',(replacement,))
        self.assertIsNone(schedule_edition(self.repo,self.index))
        with self.repo.connection() as db:
            index=db.execute('SELECT state,payload FROM gazette_indexing').fetchone()
            self.assertEqual(index['state'],'partial')
            self.assertEqual(json.loads(index['payload'])['waiting_reason'],'page_validation_changed')
        with self.assertRaises(RouteChanged):
            owned_text_batch(self.repo,association['workspace_id'],association['id'])

    def test_readable_conflicting_boundary_is_not_a_confirmed_act(self):
        lines=self.act()
        lines[-1]='END WRONG'
        self.selected_edition(lines)
        self.assertEqual(self.run_turn()[1],'partial')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gazette_index_acts WHERE state='confirmed'").fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0],0)
            from app.ingestion_gazette_repair import recovered_edition
            index=db.execute('SELECT * FROM gazette_indexing').fetchone()
            self.assertFalse(recovered_edition(db,self.repo,index,json.loads(index['payload'])))

    def test_decision_change_after_cache_read_cannot_commit_act_or_page(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        from app.ingestion_gazette import advance_edition
        _,policy,ids=self.selected_edition()
        schedule_edition(self.repo,self.index)
        job=self.queue.claim(['ingestion_gazette'])
        with self.repo.connection() as db:
            replacement=retain_decision(db,ids[1][0],policy,
                [{'role':'recheck','ordinal':0,'kind':'candidate','id':ids[1][0]}],'accepted','rechecked',{})
        original=self.repo.connection
        changed=False
        class ObservedConnection:
            def __init__(self,db):
                self.db,self.selected=db,False
            def __getattr__(self,name):
                return getattr(self.db,name)
            def execute(self,query,parameters=()):
                self.selected|='FROM page_validation_selections s' in query
                return self.db.execute(query,parameters)
        @contextmanager
        def connection():
            nonlocal changed
            with original() as db:
                observed=ObservedConnection(db)
                yield observed
            if observed.selected and not changed:
                with original() as db:
                    db.execute('UPDATE page_validation_selections SET decision_id=?,generation=2',(replacement,))
                changed=True
        with patch.object(self.repo,'connection',side_effect=connection),self.assertRaises(RouteChanged):
            advance_edition(self.repo,job)
        self.assertTrue(changed)
        with self.repo.connection() as db:
            for table in ('gazette_index_pages','gazette_index_acts','gazette_page_validation_refs'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)

    def test_cached_proof_and_boolean_cannot_replace_a_selected_decision(self):
        self.selected_edition()
        with self.repo.connection() as db:
            db.execute('DELETE FROM page_validation_selections')
            row=db.execute('SELECT payload FROM document_page_versions').fetchone()
            page=json.loads(row['payload'])
            page['independent_verification']={'accepted':True}
            page['url_numeric_proofs']=[{'verified':True}]
            db.execute('UPDATE document_page_versions SET payload=?',(json.dumps(page),))
        self.assertEqual(self.run_turn()[1],'partial')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT accepted FROM gazette_index_pages').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_page_validation_refs').fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gazette_index_acts WHERE state='confirmed'").fetchone()[0],0)

    def test_pending_first_page_does_not_stop_later_native_pages(self):
        self.prepare([self.act('A'+str(number)) for number in range(1,10)])
        self.assertEqual(self.run_turn()[1],'ready')
        digest,policy,ids=selected.select_pages(self.repo,[(number,'native') for number in range(2,9)])
        self.assertEqual(self.run_turn()[1],'partial')
        with self.repo.connection() as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM document_page_versions WHERE digest=? AND page=9 AND stage='native'",(digest,)).fetchone())
            self.assertEqual(db.execute('SELECT accepted FROM gazette_index_pages WHERE page=9').fetchone()[0],0)
            self.assertIsNone(json.loads(db.execute('SELECT payload FROM gazette_indexing').fetchone()[0])['cursor'])


class TextDecisionSQLite(unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository
    prepare=facts.FactsAssertions.prepare
    record=facts.FactsAssertions.record
    retain=facts.FactsAssertions.retain
    job=facts.FactsAssertions.job
    workspace=facts.FactsAssertions.workspace
    pending=facts.FactsAssertions.pending
    extracted=facts.FactsAssertions.extracted

    def test_text_status_and_chat_use_same_revision_and_reject_same_text_new_decision(self):
        self.extracted()
        with self.repo.connection() as db:
            digest=db.execute('SELECT digest FROM document_page_versions LIMIT 1').fetchone()[0]
            page={'page':1,'text':'Selected model transcription: salario 12345. Cargos de informatica.'}
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (digest,1,'vision',1,json.dumps(page),json.dumps({'accepted':True}),0))
        _,policy,ids=selected.select_pages(self.repo,[(1,'vision')])
        with self.repo.connection() as db:
            association=db.execute('SELECT * FROM contest_resources').fetchone()
        view=owned_text_batch(self.repo,association['workspace_id'],association['id'])
        self.assertEqual(view['pages'][0]['text'],page['text'])
        self.assertEqual(view['pages'][0]['validation']['decision_id'],ids[1][1])
        self.assertTrue(view['document_complete'])
        progress=document_progress(self.repo,association['workspace_id'],preview=True)
        self.assertEqual(progress[view['url']]['first_page']['text'],page['text'])
        original=workspace_chat_documents(self.repo,association['workspace_id'])['documents']
        self.assertTrue(workspace_documents_current(self.repo,association['workspace_id'],original))
        with self.repo.connection() as db:
            changed=retain_decision(db,ids[1][0],policy,
                [{'role':'recheck','ordinal':0,'kind':'candidate','id':ids[1][0]}],'accepted','rechecked',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=2',(changed,))
        self.assertFalse(workspace_documents_current(self.repo,association['workspace_id'],original))
        with self.repo.connection() as db:
            rejected=retain_decision(db,ids[1][0],policy,
                [{'role':'reject','ordinal':0,'kind':'candidate','id':ids[1][0]}],'rejected','changed evidence',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=3',(rejected,))
        view=owned_text_batch(self.repo,association['workspace_id'],association['id'])
        self.assertEqual(view['pages'],[])
        self.assertFalse(view['document_complete'])
        self.assertNotEqual(document_progress(self.repo,association['workspace_id'])[view['url']]['extraction_status'],'extracted')

    def test_chat_api_rejects_changed_decision_without_extraction(self):
        import tempfile
        from unittest.mock import patch
        from starlette.requests import Request
        from platform_fixtures import configure_owner
        self.extracted()
        _,policy,ids=selected.select_pages(self.repo,[(1,'native')])
        with self.repo.connection() as db:
            association=db.execute('SELECT * FROM contest_resources').fetchone()
        configure_owner(self.repo,self.entry['definition'])
        token=self.repo.login('fixture-owner','fixture-password')
        request=Request({'type':'http','headers':[(b'cookie',('dentro_session='+token).encode())]})
        def answer(question,documents,**options):
            official=next(document for document in documents if document['id'].startswith('workspace-'))
            self.assertEqual(official['pages'][0]['validation']['decision_id'],ids[1][1])
            with self.repo.connection() as db:
                decision=retain_decision(db,ids[1][0],policy,
                    [{'role':'recheck','ordinal':0,'kind':'candidate','id':ids[1][0]}],'accepted','rechecked',{})
                db.execute('UPDATE page_validation_selections SET decision_id=?,generation=2',(decision,))
            return {'answer':'Resposta','citations':[{'document_id':official['id'],'title':official['title'],'page':1}]}
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{'DENTRO_DATA_DIR':directory,'DENTRO_AGENT_ENABLED':'1'}):
            from app import main
            with patch.object(main,'REPO',self.repo),patch.object(main,'answer_question',side_effect=answer), \
                    patch('app.ingestion_page_cache.native_batch',side_effect=AssertionError('chat must use stored text')), \
                    patch('app.ingestion_controlled_process.run_controlled_process',side_effect=AssertionError('chat must not launch extraction')), \
                    self.assertRaises(main.HTTPException) as changed:
                main.chat(main.ChatRequest(question='Qual salario?',workspace_id=association['workspace_id']),request)
            self.assertEqual(changed.exception.status_code,409)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database required')
class GazetteDecisionPostgres(GazetteDecisionSQLite):
    repository=contracts.IngestionPostgresTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database required')
class TextDecisionPostgres(TextDecisionSQLite):
    repository=contracts.IngestionPostgresTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL') and os.environ.get('DENTRO_OFFICIAL_PAGE65_PDF')
                     and os.environ.get('DENTRO_OFFICIAL_PAGE65_RESPONSE'),'Private original PDF and PostgreSQL required')
class OfficialGazetteDecisionTest(unittest.TestCase):
    prepare=gazette.GazetteAssertions.prepare
    act=gazette.GazetteAssertions.act

    def test_original_page65_is_indexed_under_its_actual_worker_decision(self):
        from pathlib import Path
        from unittest.mock import patch
        import test_page_validation_jobs as jobs
        from app.worker import execute_job
        from app.job_queue import JobQueue
        from app.ingestion_resources import record_version
        from app.ingestion_gazette import register_edition
        from collectors.sources import archive_response
        case=jobs.ValidationPostgresCommitTest('test_official_pdf_through_registered_worker')
        self.addCleanup(case.doCleanups)
        case.setUp()
        validation_job=case.prepare_worker_job(official=True)
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':case.folder.name}):
            self.assertEqual(execute_job(case.repo,validation_job,str(Path(case.folder.name)/'catalog.json')).outcome,'succeeded')
        self.repo=case.repo
        self.repo.database_url=case.owner_url
        self.queue=JobQueue(self.repo)
        self.prepare([self.act()])
        with self.repo.connection() as db:
            selection=db.execute('SELECT * FROM page_validation_selections').fetchone()
            digest=selection['document_sha256']
        body=Path(os.environ['DENTRO_OFFICIAL_PAGE65_PDF']).read_bytes()
        archive=archive_response('official_fixture',body,digest)
        record_version(self.repo,self.resource,{'sha256':digest,'archive_key':archive,'media_type':'application/pdf','url':self.record['url']})
        index=register_edition(self.repo,self.source,self.record['record_key'],self.resource,2,'official:fixture')
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?) ON CONFLICT DO NOTHING',(digest,1,69))
            for number in range(1,70):
                db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                    (digest,number,'native',1,json.dumps({'page':number,'text':'Unresolved peer fixture.'}),json.dumps({'accepted':False}),0))
        self.repo.database_url=case.application_url
        with patch('app.ingestion_page_cache.native_batch',side_effect=AssertionError('index must reuse decisions')):
            for turn in range(9):
                schedule_edition(self.repo,index)
                result=execute_job(self.repo,self.queue.claim(['ingestion_gazette']),str(Path(case.folder.name)/'catalog.json'))
        self.assertEqual(result.outcome,'partial')
        with self.repo.connection() as db:
            ref=db.execute('SELECT * FROM gazette_page_validation_refs WHERE index_id=?',(index,)).fetchone()
            self.assertEqual(ref['page'],65)
            self.assertEqual(ref['decision_id'],selection['decision_id'])
            self.assertEqual(db.execute('SELECT accepted FROM gazette_index_pages WHERE index_id=? AND page=65',(index,)).fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_pages WHERE index_id=? AND accepted=1',(index,)).fetchone()[0],1)


class NativePreviewDecisionSQLite(unittest.TestCase):
    def test_native_receipt_cannot_bypass_a_rejected_current_decision(self):
        import test_ingestion_native_chat_policy as native
        from app.page_validation_store import retain_candidate,retain_policy
        from app.ingestion_workspace_text import verify_workspace_evidence
        case_type=native.NativeChatPostgresTest if getattr(self,'postgres',False) else native.NativeChatSqliteTest
        case=case_type('test_stored_verified_state_does_not_replace_native_identity_replay')
        self.addCleanup(case.doCleanups)
        case.setUp()
        workspace=case.admitted()
        with case.repo.connection() as db:
            inspection=json.loads(db.execute("SELECT payload FROM ingestion_inspection_evidence WHERE state='verified'").fetchone()[0])
            proof=inspection['lead_pdf']
            packets=[json.loads(line) for line in proof['native']['output'].splitlines()]
            policy=retain_policy(db,'fixture','b'*64,'fixture')
            candidates=[]
            for page in packets[1:]:
                page={key:value for key,value in page.items() if key!='validation'}
                candidate=retain_candidate(db,proof['document']['sha256'],page['page'],'native',page,'fixture','c'*64)
                decision=retain_decision(db,candidate,policy,[],'accepted','fixture',{})
                db.execute('INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)',
                    (proof['document']['sha256'],page['page'],policy,1,candidate,decision))
                candidates.append(candidate)
            db.execute('INSERT INTO page_validation_requirements VALUES (?,?)',(proof['document']['sha256'],policy))
        verify_workspace_evidence(case.repo,workspace)
        original=workspace_chat_documents(case.repo,workspace['id'])['documents']
        with case.repo.connection() as db:
            changed=retain_decision(db,candidates[0],policy,
                [{'role':'accepted-recheck','ordinal':0,'kind':'candidate','id':candidates[0]}],'accepted','rechecked',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=2 WHERE page=1',(changed,))
        self.assertFalse(workspace_documents_current(case.repo,workspace['id'],original))
        with case.repo.connection() as db:
            decision=retain_decision(db,candidates[0],policy,
                [{'role':'recheck','ordinal':0,'kind':'candidate','id':candidates[0]}],'rejected','changed evidence',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=2 WHERE page=1',(decision,))
        with self.assertRaises(RouteChanged):
            verify_workspace_evidence(case.repo,workspace)
        self.assertEqual(workspace_chat_documents(case.repo,workspace['id'])['documents'],[])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database required')
class NativePreviewDecisionPostgres(NativePreviewDecisionSQLite):
    postgres=True
