"""Only source-verified frozen selections can produce non-authorizing proof receipts."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from postgres_fixtures import FrozenPostgreSQLFixture
from app.ingestion_manifest_registry import register_manifest
from app.ingestion_retirement_selection import assess_selection
from app.ingestion_queue_manifest import create_manifest,capture_batch,assess_duplicates
from app.ingestion_migration_materialize import retain_destination
import test_ingestion_contracts as contracts
import test_ingestion_migration_destination as destinations


class RetirementSelectionTest(unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository
    prepare=destinations.DestinationAssertions.prepare
    record=destinations.DestinationAssertions.record
    retain=destinations.DestinationAssertions.retain
    job=destinations.DestinationAssertions.job
    downloaded_record=destinations.DestinationAssertions.downloaded_record
    workspace=destinations.DestinationAssertions.workspace
    setup_destination=destinations.DestinationAssertions.setup_destination

    def fixture(self,kind='contest_attach',catalog=True):
        _,_,self.preview=self.setup_destination()
        from app.ingestion_routes import set_route
        if catalog:set_route(self.repo,'catalog-publication','v2',0,{'reason':'actual owner route fixture'})
        if kind!='contest_attach':
            with self.repo.connection() as db:
                db.execute("UPDATE worker_jobs SET kind=? WHERE id IN ('legacy-candidate','legacy-kept')",(kind,))
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.path=Path(self.folder.name)/'manifest.sqlite'
        self.frozen=self.repo
        if hasattr(self.repo,'database_url'):
            self.frozen=FrozenPostgreSQLFixture(self.repo)
            self.addCleanup(self.frozen.close)
        create_manifest(self.frozen,self.path,'frozen',100)
        for _ in range(20):
            if capture_batch(self.frozen,self.path,'frozen',2)['complete']:break
        for _ in range(20):
            if assess_duplicates(self.path,'frozen',2)['complete']:break
        with sqlite3.connect(self.path) as db:
            pair=db.execute('SELECT id,retained_id FROM duplicates LIMIT 1').fetchone()
        self.candidate,self.kept=pair if pair else ('legacy-candidate','legacy-kept')
        self.root=Path(self.folder.name)/'registered'

    def register(self,ids=None,snapshot='frozen'):
        return register_manifest(self.repo,self.frozen,self.path,snapshot,[self.candidate] if ids is None else ids,self.root)

    def jobs(self):
        with self.repo.connection() as db:return [dict(row) for row in db.execute('SELECT * FROM worker_jobs ORDER BY id')]

    def test_repeated_assessment_is_idempotent_and_never_changes_queue(self):
        self.fixture();before=self.jobs();key=self.register()
        self.assertEqual(self.register(),key)
        result=assess_selection(self.repo,key,self.candidate)
        self.assertEqual(result['disposition'],'replacement_required')
        self.assertFalse(result['retirement_authorized'])
        self.assertEqual(assess_selection(self.repo,key,self.candidate),result)
        self.assertEqual(self.jobs(),before)
        with self.repo.connection() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_retirement_selections').fetchone()[0],1)

    def test_retained_provenance_and_live_input_are_required_for_positive_proof(self):
        self.fixture();key=self.register()
        retain_destination(self.repo,self.preview)
        before=self.jobs()
        result=assess_selection(self.repo,key,self.candidate)
        self.assertEqual(result['disposition'],'replacement_proven')
        self.assertFalse(result['retirement_authorized'])
        self.assertIn('input_identity',result['destination'])
        self.assertEqual(self.jobs(),before)
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_resource_grants SET active=0")
        self.assertNotEqual(assess_selection(self.repo,key,self.candidate)['disposition'],'replacement_proven')

    def test_incomplete_wrong_and_semantically_forged_manifests_fail_closed(self):
        self.fixture()
        with self.assertRaises(ValueError):self.register(snapshot='wrong')
        with sqlite3.connect(self.path) as db:db.execute('UPDATE metadata SET complete=0')
        with self.assertRaises(ValueError):self.register()
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE metadata SET complete=1')
            db.execute("UPDATE duplicates SET reason='administrator approved exclusion'")
        with self.assertRaisesRegex(ValueError,'trusted frozen source'):self.register()
        with self.repo.connection() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_registered_manifests').fetchone()[0],0)

    def test_registered_artifact_tampering_is_detected(self):
        self.fixture();key=self.register()
        with self.repo.connection() as db:path=db.execute('SELECT artifact_path FROM ingestion_registered_manifests WHERE id=?',(key,)).fetchone()[0]
        os.chmod(path,0o600)
        with sqlite3.connect(path) as db:db.execute("UPDATE jobs SET decision='{}'")
        before=self.jobs()
        with self.assertRaisesRegex(ValueError,'digest mismatch'):assess_selection(self.repo,key,self.candidate)
        self.assertEqual(self.jobs(),before)

    def test_modified_original_rows_and_forged_input_are_not_authority(self):
        self.fixture();key=self.register()
        with self.repo.connection() as db:db.execute('UPDATE worker_jobs SET payload=? WHERE id=?',('{}',self.candidate))
        result=assess_selection(self.repo,key,self.candidate)
        self.assertEqual(result['disposition'],'deferred')
        self.assertFalse(result['retirement_authorized'])
        self.assertEqual(result['origin_resource'],{key:self.preview['payload'][key] for key in ('origin_key','resource_key')})
        with self.assertRaises((ValueError,TypeError)):
            assess_selection(self.repo,key,{'candidate_id':self.candidate,'retirement_authorized':True})

    def test_representative_and_jobs_created_after_snapshot_are_not_absorbed(self):
        self.fixture()
        with self.assertRaisesRegex(ValueError,'Representative'):self.register([self.candidate,self.kept])
        key=self.register()
        with self.repo.connection() as db:
            db.execute("INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at) VALUES ('0-new-after-freeze','0-new-after-freeze','contest_attach','{}','queued',0,5,0,0)")
        with self.assertRaisesRegex(ValueError,'absent from frozen selection'):assess_selection(self.repo,key,'0-new-after-freeze')
        with self.assertRaises(ValueError):self.register(['0-new-after-freeze'])

    def test_both_attachment_kinds_supported_and_other_kinds_deferred(self):
        self.fixture('document_link_attach');key=self.register()
        self.assertEqual(assess_selection(self.repo,key,self.candidate)['disposition'],'replacement_required')
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET kind=? WHERE id=?',('document_links',self.candidate))
        self.assertEqual(assess_selection(self.repo,key,self.candidate)['disposition'],'deferred')

    def test_frozen_unsupported_kinds_remain_deferred_without_queue_changes(self):
        self.fixture('document_links');before=self.jobs();key=self.register()
        result=assess_selection(self.repo,key,self.candidate)
        self.assertEqual((result['kind'],result['disposition']),('document_links','deferred'))
        self.assertIsNone(result['representative_identity'])
        self.assertEqual(result['reason'],'unsupported_job_kind')
        self.assertEqual(self.jobs(),before)

    def test_views_cannot_replace_stored_frozen_rows(self):
        self.fixture()
        with sqlite3.connect(self.path) as db:
            db.execute('ALTER TABLE jobs RENAME TO stored_jobs')
            db.execute('CREATE VIEW jobs AS SELECT * FROM stored_jobs')
        with self.assertRaisesRegex(ValueError,'ordinary M01 tables'):self.register()

    def test_missing_route_state_is_not_replaced_by_an_invented_epoch(self):
        self.fixture(catalog=False);key=self.register()
        result=assess_selection(self.repo,key,self.candidate)
        self.assertEqual((result['disposition'],result['reason']),('deferred','route_state_missing'))
        self.assertIsNone(result['captured_routes']['catalog-publication'])

    def test_registered_selection_metadata_cannot_change_its_content_identity(self):
        self.fixture();key=self.register()
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_registered_manifests SET candidates=? WHERE id=?',
                       (json.dumps({'ids':[self.kept]}),key))
        with self.assertRaisesRegex(ValueError,'identity mismatch'):assess_selection(self.repo,key,self.kept)

    def test_interrupted_artifact_publication_can_retry_without_queue_changes(self):
        from unittest.mock import patch
        self.fixture();before=self.jobs()
        with patch('app.ingestion_manifest_registry.os.link',side_effect=OSError('isolated storage interruption')):
            with self.assertRaisesRegex(OSError,'storage interruption'):self.register()
        self.assertEqual(list(self.root.iterdir()),[])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_registered_manifests').fetchone()[0],0)
        self.assertEqual(assess_selection(self.repo,self.register(),self.candidate)['disposition'],'replacement_required')
        self.assertEqual(self.jobs(),before)

    def test_actual_pause_and_missing_provenance_withhold_positive_proof(self):
        from app.ingestion_routes import set_route
        self.fixture();key=self.register();retain_destination(self.repo,self.preview)
        self.assertEqual(assess_selection(self.repo,key,self.candidate)['disposition'],'replacement_proven')
        with self.repo.connection() as db:
            db.execute('DELETE FROM resource_provenance')
        result=assess_selection(self.repo,key,self.candidate)
        self.assertEqual((result['disposition'],result['reason']),('replacement_required','origin_provenance_not_retained'))
        set_route(self.repo,'shared-resources','paused',1,{'reason':'isolated actual pause'})
        result=assess_selection(self.repo,key,self.candidate)
        self.assertEqual(result['disposition'],'replacement_required')
        self.assertEqual(result['captured_routes']['shared-resources'],{'mode':'paused','epoch':2})

    def test_additive_schema_reinitialization_preserves_registered_evidence(self):
        self.fixture();key=self.register();result=assess_selection(self.repo,key,self.candidate)
        before=self.jobs()
        location=self.repo.database_url if hasattr(self.repo,'database_url') else self.repo.path
        for _ in range(2):
            type(self.repo)(location)
            self.assertEqual(assess_selection(self.repo,key,self.candidate),result)
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_schema_versions WHERE version=58').fetchone()[0],1)
        self.assertEqual(self.jobs(),before)

    def test_identity_merge_withholds_queued_and_applied_destination_proof(self):
        from app.ingestion_migration_destination import assess_destination
        from app.ingestion_work import begin_association,complete_association
        self.fixture();key=self.register();retain_destination(self.repo,self.preview)
        for work in ('queued','applied'):
            with self.subTest(work=work):
                if work=='applied':
                    job=self.queue.claim(['ingestion_reconcile'])
                    execution=begin_association(self.repo,job)
                    complete_association(self.repo,job,execution['id'],{'verified':True})
                active=assess_selection(self.repo,key,self.candidate)
                self.assertEqual(active['destination']['work'],work)
                workspace=active['destination']['workspace_id']
                with self.repo.connection() as db:
                    original=db.execute('SELECT processing_state FROM contest_workspaces WHERE id=?',(workspace,)).fetchone()[0]
                    db.execute("UPDATE contest_workspaces SET processing_state='merging' WHERE id=?",(workspace,))
                before=self.jobs()
                try:
                    for paused in (False,True):
                        self.assertEqual(assess_destination(self.repo,self.preview,allow_paused=paused)['disposition'],'deferred')
                    result=assess_selection(self.repo,key,self.candidate)
                    self.assertEqual(result['disposition'],'replacement_required')
                    self.assertFalse(result['retirement_authorized'])
                    self.assertEqual(self.jobs(),before)
                finally:
                    with self.repo.connection() as db:
                        db.execute('UPDATE contest_workspaces SET processing_state=? WHERE id=?',(original,workspace))
                self.assertEqual(assess_selection(self.repo,key,self.candidate),active)

    def test_merge_started_after_preview_is_rechecked_before_receipt_commit(self):
        from app.ingestion_migration_assessment import assess_candidate
        from app.ingestion_migration_destination import assess_destination
        from app.ingestion_retirement_selection import _store_selection
        self.fixture();key=self.register();retain_destination(self.repo,self.preview)
        with self.repo.connection() as db:
            registered=dict(db.execute('SELECT * FROM ingestion_registered_manifests WHERE id=?',(key,)).fetchone())
            rows={row['id']:dict(row) for row in db.execute('SELECT * FROM worker_jobs WHERE id IN (?,?)',(self.candidate,self.kept))}
        preliminary=assess_candidate(self.path,'frozen',self.candidate,rows[self.candidate],rows[self.kept],{},require_transition=False)
        destination=assess_destination(self.repo,preliminary)
        self.assertEqual(destination['disposition'],'destination_evidenced')
        with self.repo.connection() as db:
            db.execute("UPDATE contest_workspaces SET processing_state='merging' WHERE id=?",(destination['destination']['workspace_id'],))
        before=self.jobs()
        result=_store_selection(self.repo,registered,self.candidate,self.kept,preliminary,destination,rows,rows)
        self.assertEqual((result['disposition'],result['reason']),('replacement_required','destination_no_longer_current'))
        self.assertIsNone(result['destination'])
        self.assertEqual(self.jobs(),before)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class RetirementSelectionPostgresTest(RetirementSelectionTest):
    repository=contracts.IngestionPostgresTest.repository

    def test_record_owner_can_finish_workspace_write_while_assessment_waits(self):
        import copy,psycopg,time,uuid
        from concurrent.futures import ThreadPoolExecutor
        from psycopg.conninfo import conninfo_to_dict,make_conninfo
        from app.ingestion_migration_assessment import assess_candidate
        from app.ingestion_migration_destination import assess_destination
        from app.ingestion_retirement_selection import _store_selection
        self.fixture();key=self.register();retain_destination(self.repo,self.preview)
        with self.repo.connection() as db:
            grant=dict(db.execute('SELECT * FROM ingestion_resource_grants LIMIT 1').fetchone())
            registered=dict(db.execute('SELECT * FROM ingestion_registered_manifests WHERE id=?',(key,)).fetchone())
            rows={row['id']:dict(row) for row in db.execute('SELECT * FROM worker_jobs WHERE id IN (?,?)',(self.candidate,self.kept))}
        preliminary=assess_candidate(self.path,'frozen',self.candidate,rows[self.candidate],rows[self.kept],{},require_transition=False)
        destination=assess_destination(self.repo,preliminary)
        assessment=copy.copy(self.repo)
        name='p06_order_'+uuid.uuid4().hex
        options=conninfo_to_dict(self.repo.database_url)['options']+' -clock_timeout=5000ms'
        assessment.database_url=make_conninfo(self.repo.database_url,options=options,application_name=name)
        before=self.jobs()
        calls=[(assess_selection,(assessment,key,self.candidate)),
               (_store_selection,(assessment,registered,self.candidate,self.kept,preliminary,destination,rows,rows))]
        for operation,args in calls:
            with self.subTest(boundary=operation.__name__),psycopg.connect(self.repo.database_url) as writer,ThreadPoolExecutor(max_workers=1) as executor:
                writer.execute('SELECT revision FROM discovery_records WHERE source_id=%s AND record_key=%s FOR UPDATE',
                               (grant['source_id'],grant['record_key']))
                future=executor.submit(operation,*args)
                try:
                    for _ in range(100):
                        with self.repo.connection() as observer:
                            waiting=observer.execute("SELECT 1 FROM pg_stat_activity WHERE application_name=? AND wait_event_type='Lock'",(name,)).fetchone()
                        if waiting:break
                        time.sleep(.01)
                    self.assertTrue(waiting,'Assessment did not reach its bounded lock wait')
                    writer.execute("SET LOCAL lock_timeout='150ms'")
                    writer.execute('UPDATE contest_workspaces SET updated_at=updated_at WHERE id=%s',(grant['workspace_id'],))
                finally:
                    writer.rollback()
                self.assertEqual(future.result(timeout=6)['disposition'],'replacement_proven')
        self.assertEqual(self.jobs(),before)

    def test_locked_grant_prevents_a_partial_positive_receipt(self):
        import copy,psycopg
        from psycopg.conninfo import conninfo_to_dict,make_conninfo
        self.fixture();key=self.register();retain_destination(self.repo,self.preview)
        bounded=copy.copy(self.repo)
        options=conninfo_to_dict(self.repo.database_url)['options']+' -clock_timeout=150ms'
        bounded.database_url=make_conninfo(self.repo.database_url,options=options)
        before=self.jobs()
        with psycopg.connect(self.repo.database_url) as blocker:
            blocker.execute('UPDATE ingestion_resource_grants SET active=0')
            with self.assertRaises(psycopg.errors.LockNotAvailable):assess_selection(bounded,key,self.candidate)
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_retirement_selections').fetchone()[0],0)
            blocker.rollback()
        self.assertEqual(assess_selection(self.repo,key,self.candidate)['disposition'],'replacement_proven')
        self.assertEqual(self.jobs(),before)

    def test_application_role_cannot_register_or_forge_proofs_after_provisioning(self):
        import copy,psycopg,uuid
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        self.fixture();key=self.register()
        with self.repo.connection() as db:
            db.raw.execute((Path(__file__).parents[2]/'deploy/sql/page-validation-roles.sql').read_text())
            login='p06_app_'+uuid.uuid4().hex
            db.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB').format(sql.Identifier(login)).as_string(db.raw))
            db.execute(sql.SQL('GRANT dentro_application TO {}').format(sql.Identifier(login)).as_string(db.raw))
        application=copy.copy(self.repo);application.database_url=make_conninfo(self.repo.database_url,user=login)
        with self.assertRaises(PermissionError):register_manifest(application,self.repo,self.path,'frozen',[self.candidate],self.root)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege),application.connection() as db:
            db.execute('INSERT INTO ingestion_retirement_selections VALUES (?,?,?,?,?,?,?)',('forged',key,self.candidate,1,'replacement_proven','{}',0))
