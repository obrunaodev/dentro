from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.document_pipeline import validation_state
from app.ingestion_page_cache import obtain_native_batch
from app.ingestion_page_plan import page_plan
from app.job_queue import JobQueue
from app.page_validation_store import retain_candidate,retain_policy,retain_decision


class ValidationReaderTest(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.repo=self.repository(str(Path(self.folder.name)/'test.sqlite'))
        self.digest='a'*64
        with self.repo.connection() as db:
            self.policy=retain_policy(db,'validator','b'*64,'test')
            self.candidate=retain_candidate(db,self.digest,1,'vision',{'page':1,'text':'An official URL joined to its numeric filename.'},'extractor','c'*64)
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)',(self.digest,1,1))
            # A legacy native candidate still fails the old numeric comparison.
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (self.digest,1,'native',1,json.dumps({'page':1,'text':'An official URL with native numeric value 123.'}),json.dumps({'accepted':False}),0))
            db.execute('INSERT INTO page_validation_requirements VALUES (?,?)',(self.digest,self.policy))
        queue=JobQueue(self.repo)
        queue.enqueue('fixture','fixture',{})
        self.job=queue.claim(['fixture'])

    def repository(self,path):
        return LocalRepository(path)

    def select(self,outcome='accepted'):
        with self.repo.connection() as db:
            decision=retain_decision(db,self.candidate,self.policy,[],outcome,'url_continuation_verified',
                {'document_bounds':{'sha256':self.digest,'total_pages':1,'bytes':100}})
            db.execute('INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)',
                       (self.digest,1,self.policy,1,self.candidate,decision))
        return decision

    def test_edition_end_requires_exact_literal_and_verified_final_page(self):
        import hashlib
        from app.ingestion_gazette_validation import require_act_closing
        from app.ingestion_routes import RouteChanged
        decision=self.select()
        literal='An official URL joined to its numeric filename.'
        digest=hashlib.sha256(literal.encode()).hexdigest()
        closing={'kind':'edition_end','locator':{'page':1,'line':1,'text_sha256':digest},
                 'literal':literal,'total_pages':1,'page_evidence':{'stage':'vision','text_sha256':digest,
                 'candidate_id':self.candidate,'decision_id':decision,'policy_id':self.policy}}
        with self.repo.connection() as db:
            require_act_closing(db,self.digest,closing)
            for changed in ({**closing,'total_pages':2},{**closing,'literal':'Not the original line'}):
                with self.assertRaises(RouteChanged):require_act_closing(db,self.digest,changed)
            db.execute('DELETE FROM page_validation_selections WHERE document_sha256=?',(self.digest,))
            with self.assertRaises(RouteChanged):require_act_closing(db,self.digest,closing)

    def test_closing_dependency_rejects_removed_or_replaced_selection(self):
        import hashlib
        from app.ingestion_gazette_validation import require_act_pages
        from app.ingestion_routes import RouteChanged
        decision=self.select()
        proof={'1':{'stage':'vision','text_sha256':hashlib.sha256(b'An official URL joined to its numeric filename.').hexdigest(),
                    'candidate_id':self.candidate,'decision_id':decision,'policy_id':self.policy}}
        with self.repo.connection() as db:
            require_act_pages(db,self.digest,proof)
            db.execute('DELETE FROM page_validation_selections WHERE document_sha256=?',(self.digest,))
            with self.assertRaises(RouteChanged):require_act_pages(db,self.digest,proof)
            replacement=retain_candidate(db,self.digest,1,'vision',{'page':1,'text':'Changed closing page.'},'extractor','c'*64)
            rejected=retain_decision(db,replacement,self.policy,[],'rejected','changed',{})
            db.execute('INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)',
                (self.digest,1,self.policy,2,replacement,rejected))
            with self.assertRaises(RouteChanged):require_act_pages(db,self.digest,proof)

    def test_same_decision_through_cache_plan_and_publication(self):
        decision=self.select()
        with patch('app.ingestion_page_cache.native_batch',side_effect=AssertionError('must reuse decision')):
            cached=obtain_native_batch(self.repo,{'sha256':self.digest},1,1,1)
            with self.repo.connection() as db:
                plan=page_plan(db,self.digest)
            result=validation_state(self.repo,self.job,self.digest,1,100)
        self.assertEqual(plan['stage'],'complete')
        self.assertEqual(result['status'],'extracted')
        self.assertEqual(cached['pages'][0]['validation']['decision_id'],decision)
        self.assertEqual(result['pages'][0]['validation']['decision_id'],decision)
        self.assertEqual(result['pages'][0]['text'],cached['pages'][0]['text'])

    def test_rejected_or_missing_decision_cannot_use_legacy_boolean(self):
        with self.repo.connection() as db:
            db.execute('UPDATE document_page_versions SET validation=?',(json.dumps({'accepted':True}),))
            self.assertNotEqual(page_plan(db,self.digest)['stage'],'complete')
        self.select('rejected')
        result=validation_state(self.repo,self.job,self.digest,1,100)
        self.assertEqual(result['pages'],[])
        self.assertEqual(result['validation']['unresolved_pages'],[1])
        cached=obtain_native_batch(self.repo,{'sha256':self.digest},1,1,1)
        self.assertFalse(cached['pages'][0]['validation']['accepted'])

    def test_wrong_policy_does_not_fall_back(self):
        self.select()
        with self.repo.connection() as db:
            other=retain_policy(db,'other','d'*64,'test')
            db.execute('UPDATE page_validation_requirements SET policy_id=?',(other,))
            self.assertNotEqual(page_plan(db,self.digest)['stage'],'complete')
        self.assertEqual(validation_state(self.repo,self.job,self.digest,1,100)['pages'],[])

    def test_corrupted_candidate_is_rejected(self):
        self.select()
        with self.repo.connection() as db:
            db.execute('UPDATE page_validation_candidates SET payload=?',(json.dumps({'page':1,'text':'changed'}),))
            with self.assertRaisesRegex(ValueError,'identity mismatch'):
                page_plan(db,self.digest)

    def test_unmigrated_legacy_page_remains_compatible(self):
        legacy_digest='d'*64
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)',(legacy_digest,1,1))
            db.execute('''INSERT INTO document_page_versions
                SELECT ?,page,stage,policy_version,payload,?,created_at FROM document_page_versions WHERE digest=?''',
                (legacy_digest,json.dumps({'accepted':True}),self.digest))
            self.assertEqual(page_plan(db,legacy_digest)['stage'],'complete')
        self.assertTrue(obtain_native_batch(self.repo,{'sha256':legacy_digest},1,1,1)['pages'][0]['validation']['accepted'])

    def test_corrupted_decision_is_rejected(self):
        self.select()
        with self.repo.connection() as db:
            db.execute("UPDATE page_validation_decisions SET result=?",(json.dumps({"changed":True}),))
        with self.assertRaisesRegex(ValueError,'identity mismatch'):
            obtain_native_batch(self.repo,{'sha256':self.digest},1,1,1)
        with self.assertRaisesRegex(ValueError,'identity mismatch'):
            validation_state(self.repo,self.job,self.digest,1,100)

    def test_policy_change_before_publication_fails_closed(self):
        from contextlib import contextmanager
        from app.pdf_text import ExtractionError
        self.select()
        with self.repo.connection() as db:
            other=retain_policy(db,'replacement','d'*64,'test')
        original=self.repo.connection
        calls=0
        @contextmanager
        def connection():
            nonlocal calls
            calls+=1
            if calls == 2:
                with original() as db:
                    db.execute('UPDATE page_validation_requirements SET policy_id=?',(other,))
            with original() as db:
                yield db
        with patch.object(self.repo,'connection',side_effect=connection), self.assertRaisesRegex(ExtractionError,'policy advanced'):
            validation_state(self.repo,self.job,self.digest,1,100)

    def test_initial_metadata_fill_does_not_replace_selected_text(self):
        decision=self.select()
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_pdf_metadata')
        batch={'total_pages':1,'pages':[{'page':1,'text':'Native candidate only.',
               'validation':{'accepted':True}}],'timed_out':False}
        with patch('app.ingestion_page_cache.archived_pdf_path',return_value='/unused-test-input'):
            result=obtain_native_batch(self.repo,{'sha256':self.digest},1,1,1,reader=lambda *args,**kwargs:batch)
        self.assertEqual(result['pages'][0]['validation']['decision_id'],decision)
        self.assertEqual(result['new_pages'][0]['text'],'Native candidate only.')
        self.assertTrue(result['new_pages'][0]['validation']['accepted'])

    def test_imported_decision_id_is_not_a_resolved_check(self):
        from app.document_pipeline import _page_versions,next_page_stage
        with self.assertRaises(ValueError):
            next_page_stage({'vision':({'page':1,'text':'untrusted'}, {'accepted':True,'decision_id':'f'*64})})
        self.select()
        with self.repo.connection() as db:
            db.execute('DELETE FROM document_page_versions')
        self.assertIsNone(next_page_stage(_page_versions(self.repo,self.digest)[1]))

    def test_progressive_worker_reuses_decision_without_opening_pdf(self):
        from app.document_pipeline import advance_document
        decision=self.select()
        document={'sha256':self.digest,'archive_key':'fixture/'+self.digest,'media_type':'application/pdf'}
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':self.folder.name}), \
                patch.object(Path,'read_bytes',side_effect=AssertionError('must not open the original PDF')):
            result=advance_document(self.repo,self.job,document)
        self.assertEqual(result['status'],'extracted')
        self.assertEqual(result['pages'][0]['validation']['decision_id'],decision)

    def test_conflicting_physical_count_fails_all_readers(self):
        from app.pdf_text import ExtractionError
        self.select()
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_pdf_metadata SET total_pages=2')
            with self.assertRaises(ExtractionError):
                page_plan(db,self.digest)
        with self.assertRaises(ExtractionError):
            obtain_native_batch(self.repo,{'sha256':self.digest},1,1,1)
        with self.assertRaises(ExtractionError):
            validation_state(self.repo,self.job,self.digest,2,100)

    def test_missing_decision_waits_without_reextracting_existing_candidate(self):
        with self.repo.connection() as db:
            plan=page_plan(db,self.digest)
        self.assertEqual(plan['stage'],'waiting')
        self.assertEqual(plan['reason'],'waiting_page_validation')
        self.assertEqual(plan['unresolved_pages'],[1])
        from app.document_pipeline import _page_versions,next_page_stage,_vision_stage_pending
        stages=_page_versions(self.repo,self.digest)[1]
        self.assertIsNone(next_page_stage(stages))
        self.assertFalse(_vision_stage_pending(stages))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class ValidationReaderPostgresTest(ValidationReaderTest):
    def repository(self,path):
        from test_ingestion_contracts import IngestionPostgresTest
        return IngestionPostgresTest.repository(self,path)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL') and os.environ.get('DENTRO_OFFICIAL_PAGE65_PDF')
                     and os.environ.get('DENTRO_OFFICIAL_PAGE65_RESPONSE'),'Private original PDF and PostgreSQL required')
class OfficialReaderTest(unittest.TestCase):
    def test_real_url_decision_survives_all_readers(self):
        import test_page_validation_jobs as jobs
        from app.worker import execute_job
        from app.postgres import PostgresRepository
        case=jobs.ValidationPostgresCommitTest('test_official_pdf_through_registered_worker')
        self.addCleanup(case.doCleanups)
        case.setUp()
        job=case.prepare_worker_job(official=True)
        with patch.dict(os.environ,{'DENTRO_DATA_DIR':case.folder.name}):
            self.assertEqual(execute_job(case.repo,job,str(Path(case.folder.name)/'catalog.json')).outcome,'succeeded')
        repo=PostgresRepository(case.application_url)
        with repo.connection() as db:
            selection=db.execute('SELECT * FROM page_validation_selections').fetchone()
            digest=selection['document_sha256']
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?) ON CONFLICT DO NOTHING',(digest,1,69))
            for number in range(1,70):
                for stage in ('native','layout','ocr'):
                    db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                        (digest,number,stage,1,json.dumps({'page':number,'text':'Synthetic unresolved page in a private replay.'}),
                         json.dumps({'accepted':False}),0))
        queue=JobQueue(repo)
        queue.enqueue('fixture','reader:fixture',{})
        reader_job=queue.claim(['fixture'])
        with patch('app.ingestion_page_cache.native_batch',side_effect=AssertionError('must not extract again')):
            cached=obtain_native_batch(repo,{'sha256':digest},65,1,1)
            with repo.connection() as db:
                plan=page_plan(db,digest)
            result=validation_state(repo,reader_job,digest,69,Path(os.environ['DENTRO_OFFICIAL_PAGE65_PDF']).stat().st_size)
        self.assertEqual(cached['pages'][0]['validation']['decision_id'],selection['decision_id'])
        self.assertEqual(plan['accepted_pages'],1)
        self.assertNotIn(65,plan['unresolved_pages'])
        self.assertEqual([page['page'] for page in result['pages']],[65])
        self.assertEqual(result['pages'][0]['validation']['decision_id'],selection['decision_id'])
