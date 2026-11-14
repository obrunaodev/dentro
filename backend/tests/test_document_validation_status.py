"""API progress follows current decisions without granting access to rejected text."""
from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
import hashlib
import os
import unittest
from unittest.mock import patch
from app.ingestion_downloads import download_owned_resource
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_workspace_status import document_progress
from app.document_validation_status import summarize,combine_status
from app.page_validation_store import retain_decision
from app.source_registry import SourceRegistry
import test_ingestion_workspace_text as owned
from test_ingestion_gazette import edition_pdf
from test_ingestion_validated_pages import select_pages
from native_fixture import extract_native_fixture
import test_ingestion_contracts as contracts


class DocumentProgressTest(unittest.TestCase):
    setUp=owned.OwnedTextSqliteTest.setUp
    repository=owned.OwnedTextSqliteTest.repository
    prepare=owned.OwnedTextAssertions.prepare
    record=owned.OwnedTextAssertions.record
    retain=owned.OwnedTextAssertions.retain
    job=owned.OwnedTextAssertions.job
    workspace=owned.OwnedTextAssertions.workspace
    pending=owned.OwnedTextAssertions.pending

    def prepare_document(self):
        _,job=self.pending()
        body=edition_pdf([['Concurso publico para cargos de tecnologia da informacao e desenvolvimento.',
            'Edital de abertura com remuneracao de 12345 e requisitos especificos.']]*3)
        with patch('app.ingestion_downloads.fetch',return_value=body):download_owned_resource(self.repo,job)
        materialize_resource(self.repo,self.queue.claim(['ingestion_materialize']))
        digest=hashlib.sha256(body).hexdigest()
        extract_native_fixture(self.repo,self.queue,digest,3)
        digest,policy,ids=select_pages(self.repo,[(1,'native'),(2,'native'),(3,'native')],digest)
        with self.repo.connection() as db:
            workspace=db.execute('SELECT workspace_id FROM contest_resources').fetchone()[0]
        return workspace,digest,policy,ids

    def test_current_decisions_control_counts_and_first_page_preview(self):
        workspace,digest,policy,ids=self.prepare_document()
        before=next(iter(document_progress(self.repo,workspace,True).values()))
        self.assertEqual(before['validation_progress']['accepted_pages'],3)
        with self.repo.connection() as db:
            decision=retain_decision(db,ids[1][0],policy,[{'role':'fixture-rejection','ordinal':0,'kind':'candidate','id':ids[1][0]}],'rejected','fixture rejection',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=generation+1 WHERE document_sha256=? AND page=1',(decision,digest))
        rejected=next(iter(document_progress(self.repo,workspace,True).values()))
        status=rejected['validation_progress']
        self.assertEqual((status['accepted_pages'],status['rejected_pages'],status['total_pages']),(2,1,3))
        self.assertEqual(status['state'],'validation_rejected')
        self.assertNotEqual(status['revision'],before['validation_progress']['revision'])
        self.assertNotIn('first_page',rejected)
        self.assertFalse(any(key.startswith('_') for key in status))
        with self.repo.connection() as db:
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=generation+1 WHERE document_sha256=? AND page=1',(ids[1][1],digest))
        accepted=next(iter(document_progress(self.repo,workspace,True).values()))
        self.assertEqual(accepted['validation_progress']['rejected_pages'],0)
        self.assertIn('12345',accepted['first_page']['text'])

    def test_revocation_preserves_progress_but_withdraws_preview(self):
        workspace,_,_,_=self.prepare_document()
        publisher=SourceRegistry(self.repo).get(self.source)
        publisher['authority_status']='rejected'
        SourceRegistry(self.repo).revise(publisher,publisher['revision'],'fixture revocation')
        item=next(iter(document_progress(self.repo,workspace,True).values()))
        self.assertEqual(item['validation_progress']['state'],'boundary_unresolved')
        self.assertNotIn('first_page',item)

    def test_missing_decisions_are_pending_not_accepted(self):
        workspace,digest,_,_=self.prepare_document()
        with self.repo.connection() as db:
            db.execute('DELETE FROM page_validation_selections WHERE document_sha256=? AND page=3',(digest,))
        item=next(iter(document_progress(self.repo,workspace).values()))['validation_progress']
        self.assertEqual((item['accepted_pages'],item['pending_pages'],item['state']),(2,1,'validation_pending'))

    def test_retry_time_is_reported_only_when_a_real_job_is_scheduled(self):
        workspace,_,_,_=self.prepare_document()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='queued',attempts=1,available_at=2000000000 WHERE kind='ingestion_reconcile'")
        status=next(iter(document_progress(self.repo,workspace).values()))['validation_progress']
        self.assertEqual((status['queue_state'],status['scheduled_retry_at']),('queued',2000000000))
        with self.repo.connection() as db:db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_reconcile'")
        status=next(iter(document_progress(self.repo,workspace).values()))['validation_progress']
        self.assertEqual((status['queue_state'],status['scheduled_retry_at']),('dead',None))

    def test_progress_ignores_superseded_validation_retries(self):
        from test_page_validation_delivery import event_for
        workspace,digest,_,_=self.prepare_document()
        event_for(self.repo,digest,self.source,page=1)
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='queued',attempts=1,available_at=1900000000 WHERE kind='ingestion_validation'")
        event_for(self.repo,digest,self.source,page=1,outcome='unresolved')
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='queued',attempts=1,available_at=2000000000 WHERE kind='ingestion_validation' AND state='succeeded'")
        status=next(iter(document_progress(self.repo,workspace).values()))['validation_progress']
        self.assertEqual(status['scheduled_retry_at'],2000000000)
        self.assertIsNone(status['checked_at'])


class ProgressAggregationTest(unittest.TestCase):
    def state(self,pages,**changes):
        return summarize({'_pages':pages,'_decisions':{p:str(p) for p in pages},'_generation':[1,1],
            '_jobs':{},'_blocked':False,'_projection':False,'_policy':'fixture','_digest':'fixture','checked_at':None,**changes})

    def test_all_failure_and_pending_reasons_remain_distinct(self):
        for outcome,state in [('accepted','complete'),('rejected','validation_rejected'),('unresolved','validation_unresolved'),
                              ('validation_pending','validation_pending'),('extraction_pending','extraction_pending')]:
            with self.subTest(outcome=outcome):self.assertEqual(self.state({1:outcome})['state'],state)
        self.assertEqual(self.state({1:'accepted'},_projection=True)['state'],'projection_pending')
        self.assertEqual(self.state({1:'accepted'},_blocked=True)['state'],'boundary_unresolved')

    def test_shared_physical_pages_are_counted_once(self):
        result=combine_status(self.state({1:'accepted',2:'rejected'}),self.state({2:'rejected',3:'accepted'}))
        self.assertEqual((result['accepted_pages'],result['rejected_pages'],result['total_pages']),(2,1,3))



@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class DocumentProgressPostgresTest(DocumentProgressTest):
    repository=contracts.IngestionPostgresTest.repository


class ProgressApiTest(DocumentProgressTest):
    def test_api_list_detail_and_scope_remain_consistent_and_replay_is_blocked(self):
        import tempfile
        from starlette.requests import Request
        from platform_fixtures import configure_owner
        from test_page_validation_delivery import event_for
        workspace,digest,policy,ids=self.prepare_document()
        owner=configure_owner(self.repo,self.entry['definition'])
        preferences=self.repo.get_region_preferences(owner)
        token=self.repo.login('fixture-owner','fixture-password')
        request=Request({'type':'http','headers':[(b'cookie',('dentro_session='+token).encode())]})
        with self.repo.connection() as db:
            db.execute("UPDATE contest_workspaces SET processing_state='excluded' WHERE id='workspace'")
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{'DENTRO_DATA_DIR':directory}):
            from app import main
            with patch.object(main,'REPO',self.repo):
                detail=main.discovery_details(workspace,request)
                listed=main.discoveries(request)['items'][0]
                self.assertEqual(detail['document_counts'],listed['document_counts'])
                self.assertEqual(detail['documents'][0]['validation_progress'],next(iter(document_progress(self.repo,workspace).values()))['validation_progress'])
                self.assertEqual(detail['documents'][0]['validation_progress']['accepted_pages'],3)
                event_for(self.repo,digest,self.source,page=1)
                progress=next(iter(document_progress(self.repo,workspace).values()))['validation_progress']
                self.assertIsNotNone(progress['checked_at'])
                self.assertEqual(main.discoveries(request)['items'],[])
                with self.assertRaises(main.HTTPException) as blocked:main.discovery_details(workspace,request)
                self.assertEqual(blocked.exception.status_code,409)
                diagnostic=main.discovery_validation_progress(workspace,request)
                self.assertFalse(diagnostic['content_available'])
                self.assertFalse(diagnostic['profile_analysis_allowed'])
                self.assertEqual(diagnostic['documents'][0]['validation_progress']['rejected_page_numbers'],[1])
                self.assertEqual(set(diagnostic),{'id','source_url','documents','content_available','profile_analysis_allowed'})
                self.assertEqual(set(diagnostic['documents'][0]),{'url','validation_progress'})
                self.assertNotIn('12345',str(diagnostic))
                self.assertEqual(self.repo.get_region_preferences(owner),preferences)
                self.repo.set_region_preferences(owner,{**preferences,'branches':['legislative']})
                with self.assertRaises(main.HTTPException) as denied:main.discovery_validation_progress(workspace,request)
                self.assertEqual(denied.exception.status_code,404)
                self.repo.set_region_preferences(owner,preferences)
