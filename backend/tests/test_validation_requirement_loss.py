"""A missing routing row must never resurrect untrusted legacy cache text."""
import json
import os
import unittest
from unittest.mock import patch

import test_document_validation_status as progress
import test_ingestion_contracts as contracts
import test_page_validation_jobs as jobs
from app.page_validation_readers import MissingValidationRequirement,required_policy
from app.page_validation_store import retain_candidate,retain_decision
from app.page_validation_store import retain_policy
from app.ingestion_workspace_text import owned_text_batch,workspace_chat_documents,_pdf_pages
from app.ingestion_workspace_status import _first_page
from app.ingestion_page_plan import page_plan
from app.ingestion_page_cache import obtain_native_batch
from app.document_pipeline import validation_state
from app.ingestion_facts import _pending_pages
from app.workspace_views import workspace_documents
from app.page_validation_ingress import prepare_cpu_validation,require_cpu_policy
from app.page_validation_migration import migrate_legacy_pages
from app.job_queue import JobQueue
from app.page_validation_publication import validation_hidden_workspaces,validation_review_pending
from app.ingestion_replay_guard import pending_replay_workspaces


class RequirementLossTest(progress.DocumentProgressTest):
    def corrupt_requirement(self):
        workspace,digest,policy,ids=self.prepare_document()
        with self.repo.connection() as db:
            rejected=retain_decision(db,ids[1][0],policy,[{'role':'rejected-baseline','ordinal':0,'kind':'candidate','id':ids[1][0]}],'rejected','Test rejection',{})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=generation+1 WHERE document_sha256=? AND page=1',(rejected,digest))
            row=dict(db.execute('SELECT * FROM contest_resources').fetchone())
        self.assertEqual([page['page'] for page in owned_text_batch(self.repo,workspace,row['id'])['pages']],[2,3])
        with self.repo.connection() as db:
            db.execute('UPDATE document_page_versions SET payload=?,validation=? WHERE digest=? AND page=1 AND stage=?',
                (json.dumps({'page':1,'text':'UNVERIFIED CACHE TEXT'}),json.dumps({'accepted':True}),digest,'native'))
            db.execute('DELETE FROM page_validation_requirements WHERE document_sha256=?',(digest,))
        return workspace,digest,row

    def test_owner_side_requirement_loss_blocks_every_shared_reader(self):
        workspace,digest,association=self.corrupt_requirement()
        queue=JobQueue(self.repo);queue.enqueue('fixture','loss-reader',{});job=queue.claim(['fixture'])
        document={'sha256':digest,'media_type':'application/pdf'}
        operations=[lambda:owned_text_batch(self.repo,workspace,association['id']),
            lambda:obtain_native_batch(self.repo,document,1,1,1),
            lambda:validation_state(self.repo,job,digest,3,100)]
        for operation in operations:
            with self.subTest(operation=operation),self.assertRaises(MissingValidationRequirement):operation()
        with self.repo.connection() as db:
            for operation in (lambda:required_policy(db,digest),lambda:_first_page(db,digest),
                    lambda:page_plan(db,digest),lambda:_pending_pages(db,self.repo,association,document,'test','test')):
                with self.subTest(operation=operation),self.assertRaises(MissingValidationRequirement):operation()
        self.assertEqual(workspace_chat_documents(self.repo,workspace)['documents'],[])
        for document in workspace_documents(self.repo,workspace,include_preview=True):
            self.assertNotIn('first_page',document)

    def test_never_enrolled_legacy_archive_is_not_promoted_or_broken(self):
        digest='a'*64
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)',(digest,1,1))
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (digest,1,'native',1,json.dumps({'page':1,'text':'Explicit legacy cache'}),json.dumps({'accepted':True}),0))
        migrate_legacy_pages(self.repo,limit=1,apply=True)
        with self.repo.connection() as db:
            self.assertIsNone(required_policy(db,digest))
            self.assertEqual(_pdf_pages(db,digest,0,8)[0][0]['text'],'Explicit legacy cache')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_selections').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_legacy_pages').fetchone()[0],1)

    def test_candidate_only_is_a_fail_closed_enrollment_marker(self):
        with self.repo.connection() as db:
            retain_candidate(db,'a'*64,1,'native',{'page':1,'text':'Unverified candidate'},'test','b'*64)
            with self.assertRaises(MissingValidationRequirement):required_policy(db,'a'*64)

    def test_enrollment_before_any_candidate_cannot_return_to_legacy(self):
        with self.repo.connection() as db:
            policy=retain_policy(db,'fixture','b'*64,'fixture')
            db.execute('INSERT INTO page_validation_requirements VALUES (?,?)',('a'*64,policy))
            db.execute('UPDATE page_validation_requirements SET document_sha256=?',('c'*64,))
            db.execute('DELETE FROM page_validation_requirements')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_candidates').fetchone()[0],0)
            for digest in ('a'*64,'c'*64):
                with self.subTest(digest=digest),self.assertRaises(MissingValidationRequirement):required_policy(db,digest)

    def test_missing_requirement_also_withholds_published_facts(self):
        workspace,_,_=self.corrupt_requirement()
        with self.repo.connection() as db:
            self.assertEqual(validation_hidden_workspaces(self.repo,db,[workspace,'workspace']),{workspace})
            self.assertEqual(validation_hidden_workspaces(self.repo,db,[workspace],for_publication=True),{workspace})
            self.assertTrue(validation_review_pending(db))
        self.assertEqual(pending_replay_workspaces(self.repo,[workspace,'workspace']),{workspace})

    def test_failed_enrollment_transaction_leaves_no_marker(self):
        class AbortEnrollment(Exception):pass
        with self.assertRaises(AbortEnrollment),self.repo.connection() as db:
            policy=retain_policy(db,'fixture','b'*64,'fixture')
            db.execute('INSERT INTO page_validation_requirements VALUES (?,?)',('a'*64,policy))
            raise AbortEnrollment()
        with self.repo.connection() as db:
            self.assertIsNone(required_policy(db,'a'*64))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_enrollments').fetchone()[0],0)

    def test_additive_migration_backfills_requirements_and_retained_candidates(self):
        with self.repo.connection() as db:
            policy=retain_policy(db,'fixture','b'*64,'fixture')
            db.execute('INSERT INTO page_validation_requirements VALUES (?,?)',('a'*64,policy))
            retain_candidate(db,'c'*64,1,'native',{'page':1,'text':'Retained history'},'test','b'*64)
            db.execute('DELETE FROM page_validation_enrollments')
            postgres=hasattr(db,'raw')
            if postgres:db.execute("UPDATE application_schema_state SET fingerprint='pre-enrollment-ledger'")
        address=self.repo.database_url if postgres else self.repo.path
        self.repo.__class__(address)
        with self.repo.connection() as db:
            self.assertEqual({row[0] for row in db.execute('SELECT document_sha256 FROM page_validation_enrollments')},{'a'*64,'c'*64})
            db.execute('DELETE FROM page_validation_requirements')
            with self.assertRaises(MissingValidationRequirement):required_policy(db,'a'*64)

    def test_legitimate_producer_can_reenroll_without_reextracting(self):
        _,digest,_=self.corrupt_requirement()
        with patch.dict(os.environ,{'DENTRO_PAGE_VALIDATION_MODE':'current'}):runtime=prepare_cpu_validation()
        with self.repo.connection() as db:
            before=[dict(row) for row in db.execute('SELECT * FROM document_page_versions ORDER BY digest,page,stage')]
            revision=db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
            policy=require_cpu_policy(db,digest,runtime)
            self.assertEqual(required_policy(db,digest),policy)
            self.assertGreater(db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0],revision)
            self.assertEqual(_pdf_pages(db,digest,0,8)[0],[])
            self.assertEqual([dict(row) for row in db.execute('SELECT * FROM document_page_versions ORDER BY digest,page,stage')],before)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class RequirementLossPostgresTest(RequirementLossTest):
    repository=contracts.IngestionPostgresTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class RequirementPermissionsTest(unittest.TestCase):
    def setUp(self):
        self.fixture=jobs.ValidationPostgresCommitTest('test_application_role_cannot_insert_decision')
        self.addCleanup(self.fixture.doCleanups);self.fixture.setUp()

    def test_runtime_roles_cannot_delete_or_truncate_requirements(self):
        import psycopg
        for url in (self.fixture.application_url,self.fixture.repo.database_url):
            with psycopg.connect(url,autocommit=True) as db:
                for statement in ('DELETE FROM page_validation_requirements','TRUNCATE page_validation_requirements'):
                    with self.subTest(statement=statement),self.assertRaises(psycopg.errors.InsufficientPrivilege):db.execute(statement)
                for privilege in ('UPDATE','DELETE','TRUNCATE'):
                    self.assertFalse(db.execute("SELECT has_table_privilege(current_user,'page_validation_enrollments',%s)",(privilege,)).fetchone()[0])
        with psycopg.connect(self.fixture.application_url,autocommit=True) as db:
            for privilege in ('INSERT','UPDATE'):
                self.assertTrue(db.execute("SELECT has_table_privilege(current_user,'page_validation_requirements',%s)",(privilege,)).fetchone()[0])
            self.assertFalse(db.execute("SELECT has_table_privilege(current_user,'page_validation_candidates','DELETE,TRUNCATE')").fetchone()[0])

    def test_application_policy_writes_record_enrollment_atomically(self):
        import psycopg
        with psycopg.connect(self.fixture.application_url,autocommit=True) as db:
            policy=self.fixture.expected['policy_id']
            db.execute('INSERT INTO page_validation_requirements VALUES (%s,%s)',('d'*64,policy))
            db.execute('UPDATE page_validation_requirements SET document_sha256=%s WHERE document_sha256=%s',('e'*64,'d'*64))
            for digest in ('d'*64,'e'*64):
                self.assertIsNotNone(db.execute('SELECT 1 FROM page_validation_enrollments WHERE document_sha256=%s',(digest,)).fetchone())

    def test_application_cannot_resurrect_rejected_text_with_forged_cache(self):
        import psycopg
        from app.postgres import Connection,row_factory
        from app.page_validation_jobs import commit_validation
        from app.document_quality import POLICY_VERSION
        fixture=self.fixture
        commit_validation(fixture.repo,fixture.job,fixture.expected,{'outcome':'rejected','reason':'fixture rejection'},fixture.dependencies)
        with psycopg.connect(fixture.application_url,autocommit=True,row_factory=row_factory) as raw:
            db=Connection(raw)
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)',('a'*64,POLICY_VERSION,1))
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                ('a'*64,1,'native',POLICY_VERSION,json.dumps({'page':1,'text':'FORGED ACCEPTED TEXT'}),json.dumps({'accepted':True}),0))
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                db.execute('DELETE FROM page_validation_requirements WHERE document_sha256=?',('a'*64,))
            self.assertEqual(_pdf_pages(db,'a'*64,0,8)[0],[])
            self.assertEqual(db.execute('SELECT outcome FROM page_validation_decisions').fetchone()[0],'rejected')
