"""Paused obligations retain exact input and bounded work across actual owner changes."""
import json
import os
import unittest
from postgres_fixtures import FrozenPostgreSQLFixture

from app.ingestion_continuity import stage_continuity,activate_continuity,dispatch_continuity
from app.ingestion_retirement_selection import assess_selection
from app.ingestion_migration_materialize import retain_destination
from app.ingestion_routes import RouteChanged,set_route
from app.ingestion_work import begin_association,complete_association,repair_association_jobs
import test_ingestion_contracts as contracts
import test_retirement_selection as retirement


class ContinuityAssertions:
    prepare=retirement.RetirementSelectionTest.prepare
    record=retirement.RetirementSelectionTest.record
    retain=retirement.RetirementSelectionTest.retain
    job=retirement.RetirementSelectionTest.job
    downloaded_record=retirement.RetirementSelectionTest.downloaded_record
    workspace=retirement.RetirementSelectionTest.workspace
    setup_destination=retirement.RetirementSelectionTest.setup_destination
    fixture=retirement.RetirementSelectionTest.fixture
    register=retirement.RetirementSelectionTest.register
    jobs=retirement.RetirementSelectionTest.jobs

    def pending(self,applied=False):
        self.fixture();registration=self.register();retain_destination(self.repo,self.preview)
        if applied:
            job=self.queue.claim(['ingestion_reconcile']);execution=begin_association(self.repo,job)
            complete_association(self.repo,job,execution['id'],{'retained':'accepted text'})
        proof=assess_selection(self.repo,registration,self.candidate)
        self.association=proof['destination']['association_id']
        self.selection=proof['selection_id']
        return proof

    def pause(self):
        for domain in ('catalog-publication','shared-resources'):
            set_route(self.repo,domain,'paused',1,{'reason':'bounded continuity test pause'})

    def activate(self,expected=2):
        for domain in ('catalog-publication','shared-resources'):
            set_route(self.repo,domain,'v2',expected,{'reason':'bounded continuity test activation'})

    def snapshot(self):
        with self.repo.connection() as db:
            association=dict(db.execute('SELECT * FROM contest_resources WHERE id=?',(self.association,)).fetchone())
            job=dict(db.execute('SELECT * FROM worker_jobs WHERE job_key=?',('contest_resource:'+self.association,)).fetchone())
        return association,job

    def test_pending_resume_preserves_both_budgets_backoff_and_generation(self):
        self.pending()
        with self.repo.connection() as db:
            db.execute('UPDATE contest_resources SET attempts=2,max_attempts=7 WHERE id=?',(self.association,))
            db.execute("UPDATE worker_jobs SET attempts=3,max_attempts=8,available_at=9999999999 WHERE job_key=?",('contest_resource:'+self.association,))
        self.selection=assess_selection(self.repo,self.register(),self.candidate)['selection_id']
        self.pause();before=self.snapshot();legacy=self.jobs()
        staged=stage_continuity(self.repo,self.selection)
        self.assertEqual(stage_continuity(self.repo,self.selection),staged)
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(dispatch_continuity(self.repo,{self.source}),0)
        self.assertEqual(activate_continuity(self.repo,staged['obligation_id'])['status'],'waiting')
        self.activate()
        self.assertEqual(dispatch_continuity(self.repo,{self.source},1),1)
        result=activate_continuity(self.repo,staged['obligation_id'])
        self.assertEqual(result['status'],'bound')
        association,job=self.snapshot()
        for field in ('desired_generation','applied_generation','input_fingerprint','attempts','max_attempts','result'):
            self.assertEqual(association[field],before[0][field],field)
        for field in ('id','attempts','max_attempts','available_at','priority'):
            self.assertEqual(job[field],before[1][field],field)
        self.assertEqual(json.loads(job['payload'])['_ingestion_fence']['routes']['shared-resources'],3)
        self.assertEqual([row for row in self.jobs() if row['kind']!='ingestion_reconcile'],
                         [row for row in legacy if row['kind']!='ingestion_reconcile'])

    def test_applied_resume_does_not_replay_extraction_or_change_results(self):
        self.pending(applied=True);self.pause();before=self.snapshot()
        staged=stage_continuity(self.repo,self.selection);self.activate()
        result=activate_continuity(self.repo,staged['obligation_id'])
        self.assertEqual(result['status'],'bound');self.assertEqual(result['destination']['work'],'applied')
        after=self.snapshot()
        for field in ('result','applied_generation','desired_generation','input_fingerprint','attempts'):
            self.assertEqual(after[0][field],before[0][field],field)
        self.assertEqual(after[1],before[1])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_applications WHERE association_id=?',(self.association,)).fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_executions WHERE association_id=?',(self.association,)).fetchone()[0],1)

    def test_changed_evidence_never_activates_and_generic_repair_cannot_bypass_it(self):
        mutations=["UPDATE ingestion_resource_grants SET active=0",
                   "UPDATE ingestion_resource_state SET semantic_generation=semantic_generation+1",
                   "UPDATE ingestion_resource_state SET raw_revision=raw_revision+1",
                   "UPDATE contest_workspaces SET processing_state='merging'",
                   "UPDATE contest_workspaces SET canonical_id='workspace' WHERE id<>'workspace'",
                   'change_identity',
                   "UPDATE contest_resources SET attempts=max_attempts",
                   "UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_reconcile'",
                   "DELETE FROM linked_resource_origins WHERE origin_key='origin-one'",
                   'revoke_source']
        # Fresh stores keep each failure independent without mocking the extraction/permission engine.
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                self.setUp();self.pending();self.pause();staged=stage_continuity(self.repo,self.selection)
                if mutation=='revoke_source':
                    source=self.registry.get(self.source);source['authority_status']='rejected'
                    self.registry.revise(source,source['revision'],'official source revoked')
                elif mutation=='change_identity':
                    with self.repo.connection() as db:
                        row=db.execute('SELECT w.id,w.payload FROM contest_workspaces w JOIN contest_resources r ON r.workspace_id=w.id WHERE r.id=?',(self.association,)).fetchone()
                        payload=json.loads(row['payload']);payload['institution_id']='different-official-employer'
                        db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?',(json.dumps(payload),row['id']))
                else:
                    with self.repo.connection() as db:db.execute(mutation)
                before=self.snapshot();self.activate()
                result=activate_continuity(self.repo,staged['obligation_id'])
                self.assertEqual(result['status'],'blocked')
                self.assertEqual(self.snapshot(),before)
                repair_association_jobs(self.repo,source_ids={self.source})
                self.assertEqual(self.snapshot(),before)

    def test_second_pause_rejects_the_old_activation_obligation(self):
        self.pending();self.pause();staged=stage_continuity(self.repo,self.selection)
        self.activate()
        for domain in ('catalog-publication','shared-resources'):
            set_route(self.repo,domain,'paused',3,{'reason':'second pause'})
        self.activate(expected=4);before=self.snapshot()
        self.assertEqual(activate_continuity(self.repo,staged['obligation_id'])['status'],'blocked')
        self.assertEqual(self.snapshot(),before)

    def test_partial_activation_waits_for_both_real_owners(self):
        self.pending();self.pause();staged=stage_continuity(self.repo,self.selection);before=self.snapshot()
        set_route(self.repo,'catalog-publication','v2',2,{'reason':'first owner reactivated'})
        self.assertEqual(activate_continuity(self.repo,staged['obligation_id'])['status'],'waiting')
        self.assertEqual(dispatch_continuity(self.repo,{self.source}),0)
        self.assertEqual(self.snapshot(),before)
        set_route(self.repo,'shared-resources','v2',2,{'reason':'second owner reactivated'})
        self.assertEqual(dispatch_continuity(self.repo,{self.source}),1)
        self.assertEqual(activate_continuity(self.repo,staged['obligation_id'])['status'],'bound')

    def test_legacy_catalog_can_cut_over_with_active_v2_processing(self):
        self.pending()
        set_route(self.repo,'catalog-publication','legacy',1,{'reason':'catalog still uses compatibility publishing'})
        inspection=assess_selection(self.repo,self.register(),self.candidate)
        for domain in ('catalog-publication','shared-resources'):
            before=inspection['captured_routes'][domain]['epoch']
            set_route(self.repo,domain,'paused',before,{'reason':'actual mixed-owner cutover'})
        staged=stage_continuity(self.repo,inspection['selection_id'])
        for domain in ('catalog-publication','shared-resources'):
            paused=inspection['captured_routes'][domain]['epoch']+1
            set_route(self.repo,domain,'v2',paused,{'reason':'new actual publisher owner'})
        self.assertEqual(activate_continuity(self.repo,staged['obligation_id'])['status'],'bound')

    def test_activation_failure_rolls_back_fence_queue_and_outcome(self):
        self.pending();self.pause();staged=stage_continuity(self.repo,self.selection);self.activate();before=self.snapshot()
        with self.repo.connection() as db:
            db.execute('CREATE TABLE continuity_test_fault(enabled INTEGER NOT NULL)')
            db.execute('INSERT INTO continuity_test_fault VALUES (1)')
            if hasattr(db,'raw'):
                db.execute("""CREATE FUNCTION fail_continuity() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN IF (SELECT enabled FROM continuity_test_fault)=1 THEN
                    RAISE EXCEPTION 'injected continuity commit failure'; END IF; RETURN NEW; END $$""")
                db.execute('CREATE TRIGGER fail_continuity BEFORE UPDATE ON ingestion_destination_continuity FOR EACH ROW EXECUTE FUNCTION fail_continuity()')
            else:
                db.execute("CREATE TRIGGER fail_continuity BEFORE UPDATE ON ingestion_destination_continuity WHEN (SELECT enabled FROM continuity_test_fault)=1 BEGIN SELECT RAISE(ABORT,'injected continuity commit failure'); END")
        with self.assertRaisesRegex(Exception,'injected continuity commit failure'):
            activate_continuity(self.repo,staged['obligation_id'])
        self.assertEqual(self.snapshot(),before)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM ingestion_destination_continuity').fetchone()[0],'staged')
            db.execute('UPDATE continuity_test_fault SET enabled=0')
        self.assertEqual(activate_continuity(self.repo,staged['obligation_id'])['status'],'bound')

    def test_ordinary_recovery_preserves_queue_retry_allowance_and_backoff(self):
        self.pending()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='cancelled',attempts=3,max_attempts=8,available_at=9999999999 WHERE kind='ingestion_reconcile'")
        before=self.snapshot();repair_association_jobs(self.repo,source_ids={self.source});after=self.snapshot()
        for field in ('attempts','max_attempts','available_at','id'):
            self.assertEqual(after[1][field],before[1][field],field)
        self.assertEqual(after[1]['state'],'queued')
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='cancelled',attempts=max_attempts WHERE kind='ingestion_reconcile'")
        repair_association_jobs(self.repo,source_ids={self.source})
        self.assertEqual(self.snapshot()[0]['state'],'failed')
        self.assertEqual(self.snapshot()[1]['state'],'cancelled')

    def test_live_old_epoch_lease_waits_then_rebinds_without_reset(self):
        self.pending();self.pause();staged=stage_continuity(self.repo,self.selection)
        job=self.queue.claim(['ingestion_reconcile'])
        with self.assertRaises(RouteChanged):begin_association(self.repo,job)
        self.activate();before=self.snapshot()
        self.assertEqual(activate_continuity(self.repo,staged['obligation_id'])['status'],'waiting')
        self.assertEqual(self.snapshot(),before)
        self.queue.cancel_superseded(job,'old actual ownership fenced the pending handoff')
        self.assertEqual(activate_continuity(self.repo,staged['obligation_id'])['status'],'bound')
        self.assertEqual(self.snapshot()[1]['attempts'],job['attempts'])

    def test_staging_needs_actual_pause_and_crash_keeps_old_work(self):
        self.pending();before=self.snapshot()
        with self.assertRaises(RouteChanged):stage_continuity(self.repo,self.selection)
        self.assertEqual(self.snapshot(),before);self.pause()
        with self.repo.connection() as db:
            db.execute('CREATE TABLE continuity_stage_fault(enabled INTEGER NOT NULL)')
            db.execute('INSERT INTO continuity_stage_fault VALUES (1)')
            if hasattr(db,'raw'):
                db.execute("""CREATE FUNCTION fail_stage() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
                    IF (SELECT enabled FROM continuity_stage_fault)=1 THEN RAISE EXCEPTION 'stage failure'; END IF;
                    RETURN NEW; END $$""")
                db.execute('CREATE TRIGGER fail_stage BEFORE INSERT ON ingestion_destination_continuity FOR EACH ROW EXECUTE FUNCTION fail_stage()')
            else:
                db.execute("CREATE TRIGGER fail_stage BEFORE INSERT ON ingestion_destination_continuity WHEN (SELECT enabled FROM continuity_stage_fault)=1 BEGIN SELECT RAISE(ABORT,'stage failure'); END")
        with self.assertRaisesRegex(Exception,'stage failure'):stage_continuity(self.repo,self.selection)
        self.assertEqual(self.snapshot(),before)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_destination_continuity').fetchone()[0],0)
            db.execute('UPDATE continuity_stage_fault SET enabled=0')
        self.assertEqual(stage_continuity(self.repo,self.selection)['status'],'staged')

    def test_staged_cutover_proof_requires_current_evidence_and_budget(self):
        from app.ingestion_continuity import validate_staged_continuity
        from app.ingestion_storage import transaction
        self.pending();self.pause();staged=stage_continuity(self.repo,self.selection)
        with transaction(self.repo) as db:
            proof=validate_staged_continuity(db,staged['obligation_id'])
        self.assertFalse(proof['retirement_authorized'])
        self.assertTrue(proof['destination']['work'].endswith('_requires_rebinding'))
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE kind='ingestion_reconcile'")
        with transaction(self.repo) as db:validate_staged_continuity(db,staged['obligation_id'])
        with self.repo.connection() as db:db.execute("UPDATE ingestion_destination_continuity SET state='blocked'")
        self.assertEqual(stage_continuity(self.repo,self.selection)['status'],'blocked')
        with self.repo.connection() as db:db.execute('UPDATE ingestion_resource_grants SET active=0')
        with self.assertRaises(RouteChanged),transaction(self.repo) as db:
            validate_staged_continuity(db,staged['obligation_id'])

    def test_additive_schema_replay_preserves_staged_obligations(self):
        self.pending();self.pause();staged=stage_continuity(self.repo,self.selection);before=self.snapshot()
        location=self.repo.database_url if hasattr(self.repo,'database_url') else self.repo.path
        if hasattr(self.repo,'database_url'):
            with self.repo.connection() as db:db.execute("UPDATE application_schema_state SET fingerprint='replay additive schema'")
        for _ in range(2):type(self.repo)(location)
        self.assertEqual(stage_continuity(self.repo,self.selection),staged)
        self.assertEqual(self.snapshot(),before)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_schema_versions WHERE version=59').fetchone()[0],1)

    def test_independent_origins_coalesce_and_revocation_does_not_erase_the_other(self):
        from pathlib import Path
        from app.ingestion_admission import admit_record
        from app.ingestion_manifest_registry import register_manifest
        from app.ingestion_migration_assessment import assess_candidate
        from app.ingestion_queue_manifest import create_manifest,capture_batch,assess_duplicates
        self.pending();original=self.snapshot()
        with self.repo.connection() as db:
            url=db.execute('SELECT url FROM linked_resources WHERE resource_key=?',(self.preview['payload']['resource_key'],)).fetchone()[0]
        second,=self.retain(self.record('independent',document_url=url));admit_record(self.repo,self.job(second))
        with self.repo.connection() as db:
            observation=db.execute('SELECT observation_id FROM discovery_record_observations WHERE source_id=? AND record_key=? ORDER BY revision DESC LIMIT 1',(self.source,second['record_key'])).fetchone()[0]
            db.execute("UPDATE linked_resource_origins SET observation_id=? WHERE origin_key='origin-two'",(observation,))
            payload=json.dumps({**self.preview['payload'],'origin_key':'origin-two'})
            for name in ('other-candidate','other-kept'):
                db.execute("INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at) VALUES (?,?,'contest_attach',?,'queued',0,5,0,0)",(name,name,payload))
            rows={row['id']:dict(row) for row in db.execute("SELECT * FROM worker_jobs WHERE id IN ('other-candidate','other-kept')")}
        frozen=FrozenPostgreSQLFixture(self.repo)
        self.addCleanup(frozen.close)
        path=Path(self.folder.name)/'two.sqlite';create_manifest(frozen,path,'two',100)
        self.assertTrue(capture_batch(frozen,path,'two')['complete'])
        self.assertTrue(assess_duplicates(path,'two')['complete'])
        registration=register_manifest(self.repo,frozen,path,'two',[self.candidate,'other-kept'],self.root)
        proposal=assess_candidate(path,'two','other-kept',rows['other-kept'],rows['other-candidate'],{},require_transition=False)
        retain_destination(self.repo,proposal)
        first=assess_selection(self.repo,registration,self.candidate)
        second=assess_selection(self.repo,registration,'other-kept')
        self.pause()
        obligations=[stage_continuity(self.repo,entry['selection_id']) for entry in (first,second)]
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE record_key=?',(first['destination']['record_key'],))
        self.activate()
        self.assertEqual(activate_continuity(self.repo,obligations[0]['obligation_id'])['status'],'blocked')
        self.assertEqual(activate_continuity(self.repo,obligations[1]['obligation_id'])['status'],'bound')
        association,job=self.snapshot()
        self.assertEqual(association['desired_generation'],original[0]['desired_generation'])
        self.assertEqual(job['id'],original[1]['id'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources WHERE id=?',(self.association,)).fetchone()[0],1)
            edges=[json.loads(row['payload']) for row in db.execute('SELECT payload FROM resource_provenance WHERE association_id=?',(self.association,))]
            self.assertEqual({edge['legacy_origin_key'] for edge in edges if 'legacy_origin_key' in edge},{'origin-one','origin-two'})
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE job_key=?",('contest_resource:'+self.association,))
        repair_association_jobs(self.repo,source_ids={self.source})
        self.assertEqual(self.snapshot()[1]['state'],'queued')


class ContinuitySQLiteTest(ContinuityAssertions,unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class ContinuityPostgresTest(ContinuityAssertions,unittest.TestCase):
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionPostgresTest.repository

    def test_concurrent_activation_coalesces_one_job_without_reset(self):
        from concurrent.futures import ThreadPoolExecutor
        self.pending();self.pause();staged=stage_continuity(self.repo,self.selection);self.activate();before=self.snapshot()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results=list(executor.map(lambda _:activate_continuity(self.repo,staged['obligation_id']),range(2)))
        self.assertEqual([result['status'] for result in results],['bound','bound'])
        self.assertEqual(self.snapshot()[1]['id'],before[1]['id'])
        self.assertEqual(self.snapshot()[1]['attempts'],before[1]['attempts'])
        self.assertEqual(self.snapshot()[0]['desired_generation'],before[0]['desired_generation'])

    def test_runtime_can_activate_but_cannot_forge_the_immutable_obligation(self):
        import copy,psycopg,uuid
        from pathlib import Path
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        self.pending();self.pause();staged=stage_continuity(self.repo,self.selection)
        with self.repo.connection() as db:
            db.raw.execute((Path(__file__).parents[2]/'deploy/sql/page-validation-roles.sql').read_text())
            login='p07_app_'+uuid.uuid4().hex
            db.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB').format(sql.Identifier(login)).as_string(db.raw))
            db.execute(sql.SQL('GRANT dentro_application TO {}').format(sql.Identifier(login)).as_string(db.raw))
        runtime=copy.copy(self.repo);runtime.database_url=make_conninfo(self.repo.database_url,user=login)
        with self.assertRaises(PermissionError):stage_continuity(runtime,self.selection)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege),runtime.connection() as db:
            db.execute("UPDATE ingestion_destination_continuity SET payload='{}'")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege),runtime.connection() as db:
            db.execute('INSERT INTO ingestion_destination_continuity SELECT * FROM ingestion_destination_continuity')
        self.activate()
        self.assertEqual(activate_continuity(runtime,staged['obligation_id'])['status'],'bound')
