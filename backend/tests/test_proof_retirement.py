"""Proof-gated retirement preserves frozen originals and recoverable P07 destinations."""
from postgres_fixtures import bootstrap_test_runtime,FrozenPostgreSQLFixture
bootstrap_test_runtime()
import copy
import json
import os
from pathlib import Path
import unittest
from concurrent.futures import ThreadPoolExecutor

from app.ingestion_continuity import stage_continuity,activate_continuity
from app.ingestion_manifest_registry import register_manifest
from app.ingestion_queue_manifest import create_manifest,capture_batch,assess_duplicates
from app.ingestion_retirement import retire_jobs
from app.ingestion_retirement_selection import assess_selection
from app.ingestion_storage import IngestionContention
from app.ingestion_routes import RouteChanged
import test_ingestion_contracts as contracts
from test_ingestion_continuity import ContinuityAssertions


class RetirementFixture:
    setUp=contracts.IngestionContractsTest.setUp
    repository=contracts.IngestionContractsTest.repository
    prepare=ContinuityAssertions.prepare
    record=ContinuityAssertions.record
    retain=ContinuityAssertions.retain
    job=ContinuityAssertions.job
    downloaded_record=ContinuityAssertions.downloaded_record
    workspace=ContinuityAssertions.workspace
    setup_destination=ContinuityAssertions.setup_destination
    fixture=ContinuityAssertions.fixture
    register=ContinuityAssertions.register
    jobs=ContinuityAssertions.jobs
    pending=ContinuityAssertions.pending
    pause=ContinuityAssertions.pause
    activate=ContinuityAssertions.activate
    snapshot=ContinuityAssertions.snapshot

    def ready(self,budgets=False):
        inspection=self.pending()
        self.registration=inspection['manifest_id']
        if budgets:
            with self.repo.connection() as db:
                db.execute('UPDATE contest_resources SET attempts=2,max_attempts=7 WHERE id=?',(self.association,))
                db.execute('UPDATE worker_jobs SET attempts=3,max_attempts=8,available_at=9999999999 WHERE job_key=?',('contest_resource:'+self.association,))
        self.pause()
        obligation=stage_continuity(self.repo,self.selection)['obligation_id']
        self.proofs={self.candidate:obligation}
        return obligation

    def apply(self,proofs=None,name='proof',**options):
        return retire_jobs(self.repo,name,'Verified supersession',registration_id=self.registration,
            continuity_ids=self.proofs if proofs is None else proofs,**options)

    def rows(self,table):
        with self.repo.connection() as db:return [dict(row) for row in db.execute('SELECT * FROM '+table)]

    def register_current(self,ids,name):
        frozen=self.repo
        if hasattr(self.repo,'database_url'):
            frozen=FrozenPostgreSQLFixture(self.repo);self.addCleanup(frozen.close)
        path=Path(self.folder.name)/(name+'.sqlite')
        create_manifest(frozen,path,name,100)
        self.assertTrue(capture_batch(frozen,path,name)['complete'])
        self.assertTrue(assess_duplicates(path,name)['complete'])
        return register_manifest(self.repo,frozen,path,name,ids,self.root)


class ProofRetirementTest(RetirementFixture,unittest.TestCase):
    def test_reason_only_path_never_cancels_work(self):
        self.ready();before=self.jobs()
        with self.assertRaisesRegex(ValueError,'registered manifest'):
            retire_jobs(self.repo,'unsafe','Superseded by proven v2 work')
        self.assertEqual(self.jobs(),before)
        self.assertEqual(self.rows('ingestion_retired_jobs'),[])

    def test_atomic_original_proof_and_counts_repeat_without_resetting_destination(self):
        obligation=self.ready(budgets=True);before=self.jobs();destination=self.snapshot()
        original=next(row for row in before if row['id']==self.candidate)
        result=self.apply()
        self.assertTrue(result['complete'])
        self.assertEqual(result['counts'],{'contest_attach':1})
        self.assertEqual(self.apply()['counts'],result['counts'])
        self.assertEqual(self.snapshot(),destination)
        journal,=self.rows('ingestion_retired_jobs')
        self.assertEqual(json.loads(journal['previous_row']),original)
        member,=self.rows('ingestion_retirement_members')
        receipt=json.loads(member['receipt'])
        self.assertEqual(receipt['obligation_id'],obligation)
        self.assertEqual(receipt['manifest_id'],self.registration)
        self.assertEqual(member['outcome'],'retired')
        self.assertEqual(next(row for row in self.jobs() if row['id']==self.kept),next(row for row in before if row['id']==self.kept))
        self.activate()
        self.assertEqual(activate_continuity(self.repo,obligation)['status'],'bound')
        current=self.snapshot()
        self.assertEqual([current[0][key] for key in ('attempts','max_attempts','desired_generation','applied_generation')],
                         [destination[0][key] for key in ('attempts','max_attempts','desired_generation','applied_generation')])
        self.assertEqual([current[1][key] for key in ('attempts','max_attempts','available_at','id')],
                         [destination[1][key] for key in ('attempts','max_attempts','available_at','id')])

    def test_applied_destination_retires_without_another_extraction(self):
        inspection=self.pending(applied=True);self.registration=inspection['manifest_id'];self.pause()
        obligation=stage_continuity(self.repo,self.selection)['obligation_id']
        self.proofs={self.candidate:obligation}
        before=self.snapshot();applications=self.rows('ingestion_applications')
        self.assertTrue(self.apply()['complete'])
        self.activate()
        self.assertEqual(activate_continuity(self.repo,obligation)['status'],'bound')
        self.assertEqual(self.rows('ingestion_applications'),applications)
        self.assertEqual(self.snapshot()[0]['applied_generation'],before[0]['applied_generation'])
        self.assertEqual(self.snapshot()[1]['state'],'succeeded')

    def test_deferred_candidate_can_be_retried_after_scan_cursor_passes(self):
        self.ready();before=self.jobs()
        deferred=self.apply(proofs={})
        self.assertTrue(deferred['scan_complete'])
        self.assertFalse(deferred['complete'])
        self.assertEqual(deferred['deferred_ids'],[self.candidate])
        self.assertEqual(deferred['cursor'],self.candidate)
        self.assertEqual(self.jobs(),before)
        self.assertTrue(self.apply()['complete'])
        self.assertEqual(len(self.rows('ingestion_retired_jobs')),1)

    def test_revoked_grant_defers_without_cancellation(self):
        self.ready();before=self.jobs()
        with self.repo.connection() as db:db.execute('UPDATE ingestion_resource_grants SET active=0')
        self.assertFalse(self.apply()['complete'])
        self.assertEqual(self.jobs(),before)
        self.assertEqual(self.rows('ingestion_retired_jobs'),[])

    def test_changed_bytes_defers_without_cancellation(self):
        self.ready();before=self.jobs()
        with self.repo.connection() as db:db.execute('UPDATE ingestion_resource_state SET raw_revision=raw_revision+1')
        self.assertFalse(self.apply()['complete'])
        self.assertEqual(self.jobs(),before)

    def test_modified_original_cannot_be_cancelled(self):
        self.ready()
        with self.repo.connection() as db:db.execute('UPDATE worker_jobs SET priority=priority+1 WHERE id=?',(self.candidate,))
        before=self.jobs()
        self.assertFalse(self.apply()['complete'])
        self.assertEqual(self.jobs(),before)

    def test_unsupported_and_post_snapshot_jobs_are_not_selected(self):
        self.fixture('document_links');self.registration=self.register();self.proofs={};self.pause()
        with self.repo.connection() as db:
            db.execute("INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at) VALUES ('0-later','later','semantic_index','{}','queued',0,5,0,0)")
        before=self.jobs()
        result=self.apply()
        self.assertEqual(result['deferred_ids'],[self.candidate])
        self.assertFalse(result['complete'])
        self.assertEqual(self.jobs(),before)

    def test_tampered_manifest_and_foreign_ids_fail_closed(self):
        self.ready();before=self.jobs()
        with self.assertRaisesRegex(ValueError,'absent from registered'):
            self.apply(proofs={'foreign':next(iter(self.proofs.values()))})
        with self.assertRaisesRegex(ValueError,'Unknown continuity'):
            self.apply(proofs={self.candidate:'unknown'})
        with self.repo.connection() as db:path=Path(db.execute('SELECT artifact_path FROM ingestion_registered_manifests').fetchone()[0])
        os.chmod(path,0o600)
        with path.open('ab') as stream:stream.write(b'tampered')
        with self.assertRaises(ValueError):self.apply()
        self.assertEqual(self.jobs(),before)

    def test_legacy_plan_and_journal_are_preserved_but_cannot_resume(self):
        self.ready();before=self.jobs()
        original=next(row for row in before if row['id']==self.candidate)
        with self.repo.connection() as db:
            db.execute("INSERT INTO ingestion_migrations VALUES ('jobs:old','','{}',0,0)")
            db.execute("INSERT INTO ingestion_retirement_plans VALUES ('jobs:old','[]','{}','old reason')")
            db.execute('INSERT INTO ingestion_retired_jobs VALUES (?,?,?,?,?)',('jobs:old','historic',json.dumps(original),'old reason',0))
        journals=self.rows('ingestion_retired_jobs')
        with self.assertRaisesRegex(ValueError,'Historical broad'):self.apply(name='old')
        self.assertEqual(self.rows('ingestion_retired_jobs'),journals)
        self.assertEqual(self.jobs(),before)

    def test_plan_cannot_resume_with_changed_reason_or_epochs(self):
        self.ready();self.apply(proofs={})
        with self.assertRaisesRegex(RouteChanged,'plan'):
            retire_jobs(self.repo,'proof','Changed reason',registration_id=self.registration,continuity_ids=self.proofs)
        from app.ingestion_routes import set_route
        set_route(self.repo,'shared-resources','paused',2,{'reason':'new pause'})
        with self.assertRaisesRegex(RouteChanged,'plan'):self.apply()
        self.assertEqual(self.rows('ingestion_retired_jobs'),[])

    def test_cancellation_failure_rolls_back_plan_journal_cursor_and_members(self):
        self.ready();before=self.jobs()
        with self.repo.connection() as db:
            db.execute('CREATE TABLE retirement_fault(enabled INTEGER)')
            db.execute('INSERT INTO retirement_fault VALUES (1)')
            if hasattr(db,'raw'):
                db.execute("CREATE FUNCTION retirement_fault() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.state='cancelled' AND (SELECT enabled FROM retirement_fault)=1 THEN RAISE EXCEPTION 'injected retirement failure'; END IF; RETURN NEW; END $$")
                db.execute('CREATE TRIGGER retirement_fault BEFORE UPDATE ON worker_jobs FOR EACH ROW EXECUTE FUNCTION retirement_fault()')
            else:
                db.execute("CREATE TRIGGER retirement_fault BEFORE UPDATE ON worker_jobs WHEN NEW.state='cancelled' AND (SELECT enabled FROM retirement_fault)=1 BEGIN SELECT RAISE(ABORT,'injected retirement failure'); END")
        with self.assertRaisesRegex(Exception,'injected retirement failure'):self.apply()
        self.assertEqual(self.jobs(),before)
        for table in ('ingestion_retirement_bindings','ingestion_retirement_members','ingestion_retired_jobs'):
            self.assertEqual(self.rows(table),[])
        with self.repo.connection() as db:
            self.assertIsNone(db.execute("SELECT * FROM ingestion_migrations WHERE id='jobs:proof'").fetchone())
            db.execute('UPDATE retirement_fault SET enabled=0')
        self.assertTrue(self.apply()['complete'])

    def test_live_legacy_lease_blocks_retirement_without_mutation(self):
        self.ready()
        with self.repo.connection() as db:
            db.execute("INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at) VALUES ('live','live','semantic_index','{}','queued',0,5,0,0)")
        lease=self.queue.claim(['semantic_index'])
        self.assertIsNotNone(lease)
        before=self.jobs()
        with self.assertRaisesRegex(ValueError,'drain'):self.apply()
        self.assertEqual(self.jobs(),before)
        self.queue.cancel_superseded(lease,'Owner paused before legacy completion')
        self.assertTrue(self.apply()['complete'])

    def test_cursor_failure_rolls_back_already_written_cancellation_and_proof(self):
        self.ready();before=self.jobs()
        with self.repo.connection() as db:
            db.execute('CREATE TABLE cursor_fault(enabled INTEGER)')
            db.execute('INSERT INTO cursor_fault VALUES (1)')
            if hasattr(db,'raw'):
                db.execute("CREATE FUNCTION cursor_fault() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.id='jobs:proof' AND (SELECT enabled FROM cursor_fault)=1 THEN RAISE EXCEPTION 'cursor commit failed'; END IF; RETURN NEW; END $$")
                db.execute('CREATE TRIGGER cursor_fault BEFORE UPDATE ON ingestion_migrations FOR EACH ROW EXECUTE FUNCTION cursor_fault()')
            else:
                db.execute("CREATE TRIGGER cursor_fault BEFORE UPDATE ON ingestion_migrations WHEN NEW.id='jobs:proof' AND (SELECT enabled FROM cursor_fault)=1 BEGIN SELECT RAISE(ABORT,'cursor commit failed'); END")
        with self.assertRaisesRegex(Exception,'cursor commit failed'):self.apply()
        self.assertEqual(self.jobs(),before)
        self.assertEqual(self.rows('ingestion_retired_jobs'),[])
        self.assertEqual(self.rows('ingestion_retirement_members'),[])
        with self.repo.connection() as db:db.execute('UPDATE cursor_fault SET enabled=0')
        self.assertTrue(self.apply()['complete'])

    def test_schema_reinitialization_preserves_registered_journals(self):
        self.ready();self.apply();before=self.rows('ingestion_retirement_members')
        user=self.repo.create_user('preserved-user','private-test-password')
        self.repo.set_profile(user,'Retained private profile')
        for _ in range(2):
            if hasattr(self.repo,'database_url'):
                with self.repo.connection() as db:
                    db.execute("UPDATE application_schema_state SET fingerprint='exercise additive retirement migration'")
            self.repo=self.repository(self.repo.database_url if hasattr(self.repo,'database_url') else self.repo.path)
        self.assertEqual(self.rows('ingestion_retirement_members'),before)
        self.assertEqual(len(self.rows('ingestion_retired_jobs')),1)
        self.assertEqual(self.repo.get_profile(user),'Retained private profile')

    def test_a_representative_reserved_by_one_plan_cannot_be_retired_by_another(self):
        first=self.pending();first_registration=first['manifest_id'];first_selection=self.selection
        with self.repo.connection() as db:
            payload=db.execute('SELECT payload FROM worker_jobs WHERE id=?',(self.kept,)).fetchone()[0]
            db.execute("INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at) VALUES ('0-earlier','earlier','contest_attach',?,'queued',0,5,0,0)",(payload,))
        second_registration=self.register_current([self.kept],'second-plan')
        second=assess_selection(self.repo,second_registration,self.kept)
        self.assertEqual(second['disposition'],'replacement_proven')
        self.pause()
        first_obligation=stage_continuity(self.repo,first_selection)['obligation_id']
        second_obligation=stage_continuity(self.repo,second['selection_id'])['obligation_id']
        self.registration=first_registration;self.proofs={self.candidate:first_obligation}
        self.assertFalse(self.apply(proofs={})['complete'])
        blocked=retire_jobs(self.repo,'other','Other plan',registration_id=second_registration,
            continuity_ids={self.kept:second_obligation})
        self.assertFalse(blocked['complete'])
        self.assertEqual(blocked['deferred_ids'],[self.kept])
        self.assertTrue(self.apply()['complete'])
        self.assertEqual(next(row for row in self.jobs() if row['id']==self.kept)['state'],'queued')

    def test_shared_representative_survives_separate_candidate_batches(self):
        self.pending()
        with self.repo.connection() as db:
            payload=db.execute('SELECT payload FROM worker_jobs WHERE id=?',(self.kept,)).fetchone()[0]
            db.execute("INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at) VALUES ('zz-second','second','contest_attach',?,'queued',0,5,0,0)",(payload,))
        self.registration=self.register_current([self.candidate,'zz-second'],'shared-representative')
        inspections=[assess_selection(self.repo,self.registration,key) for key in (self.candidate,'zz-second')]
        self.assertTrue(all(row['disposition']=='replacement_proven' for row in inspections))
        self.pause()
        self.proofs={row['candidate_id']:stage_continuity(self.repo,row['selection_id'])['obligation_id'] for row in inspections}
        self.assertFalse(self.apply(batch_size=1)['complete'])
        self.assertTrue(self.apply(batch_size=1)['complete'])
        self.assertEqual(self.apply()['counts'],{'contest_attach':2})
        self.assertEqual(next(row for row in self.jobs() if row['id']==self.kept)['state'],'queued')


class RetirementSQLiteCompatibilityTest(ProofRetirementTest):
    def repository(self,path):
        from app.legacy_sqlite import LegacySQLiteRepository
        return LegacySQLiteRepository(str(path))


class RetirementPostgresRaceTest(RetirementFixture,unittest.TestCase):
    def waiting(self,repo,name):
        import time
        for _ in range(100):
            with repo.connection() as db:
                row=db.execute("SELECT 1 FROM pg_stat_activity WHERE application_name=? AND wait_event_type='Lock'",(name,)).fetchone()
            if row:return
            time.sleep(.005)
        self.fail('Retirement did not reach its bounded proof lock wait')

    def test_concurrent_calls_coalesce_or_defer_with_one_journal(self):
        self.ready()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(self.apply) for _ in range(2)]
            for future in futures:
                try:future.result(timeout=12)
                except IngestionContention:pass
        self.assertTrue(self.apply()['complete'])
        self.assertEqual(len(self.rows('ingestion_retired_jobs')),1)
        self.assertEqual(self.apply()['counts'],{'contest_attach':1})

    def test_queue_maintenance_lock_never_waits_behind_a_writer(self):
        import psycopg
        self.ready();before=self.jobs()
        with psycopg.connect(self.repo.database_url) as writer:
            writer.execute('LOCK TABLE worker_jobs IN ROW EXCLUSIVE MODE')
            with self.assertRaises(IngestionContention):self.apply()
        self.assertEqual(self.jobs(),before)
        self.assertTrue(self.apply()['complete'])

    def test_destination_changed_while_commit_waits_is_not_cancelled(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        self.ready();before=self.jobs()
        contender=copy.copy(self.repo)
        contender.database_url=make_conninfo(self.repo.database_url,application_name='p08-destination-race')
        with psycopg.connect(self.repo.database_url) as writer,ThreadPoolExecutor(max_workers=1) as pool:
            writer.execute("UPDATE contest_resources SET input_fingerprint='changed' WHERE id=%s",(self.association,))
            future=pool.submit(retire_jobs,contender,'proof','Verified supersession',registration_id=self.registration,continuity_ids=self.proofs)
            self.waiting(self.repo,'p08-destination-race')
            writer.commit()
            try:self.assertFalse(future.result(timeout=5)['complete'])
            except IngestionContention:pass
        self.assertEqual(self.jobs(),before)
        self.assertEqual(self.rows('ingestion_retired_jobs'),[])

    def test_late_blocked_obligation_and_provenance_are_checked_under_locks(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        obligation=self.ready();before=self.jobs()
        contender=copy.copy(self.repo)
        contender.database_url=make_conninfo(self.repo.database_url,application_name='p08-obligation-race')
        with psycopg.connect(self.repo.database_url) as writer,ThreadPoolExecutor(max_workers=1) as pool:
            writer.execute('SELECT id FROM ingestion_destination_continuity WHERE id=%s FOR UPDATE',(obligation,))
            future=pool.submit(retire_jobs,contender,'proof','Verified supersession',registration_id=self.registration,continuity_ids=self.proofs)
            self.waiting(self.repo,'p08-obligation-race')
            with self.repo.connection() as deletion:
                deletion.execute("SET LOCAL lock_timeout='100ms'")
                with self.assertRaises(psycopg.errors.LockNotAvailable):
                    deletion.execute('DELETE FROM resource_provenance WHERE association_id=?',(self.association,))
            writer.execute("UPDATE ingestion_destination_continuity SET state='blocked' WHERE id=%s",(obligation,))
            writer.commit()
            try:self.assertFalse(future.result(timeout=5)['complete'])
            except IngestionContention:pass
        self.assertEqual(self.jobs(),before)
        self.assertEqual(self.rows('ingestion_retired_jobs'),[])

    def test_runtime_credentials_cannot_cancel_or_forge_retirement_evidence(self):
        import psycopg,subprocess,sys,uuid
        from psycopg import sql
        from psycopg.conninfo import make_conninfo,conninfo_to_dict
        self.ready();before=self.jobs()
        app='p08_app_'+uuid.uuid4().hex;validator='p08_validator_'+uuid.uuid4().hex
        with psycopg.connect(self.repo.database_url) as db:
            for role in (app,validator):
                db.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE').format(sql.Identifier(role)))
        schema=conninfo_to_dict(self.repo.database_url)['options'].split('search_path=')[-1].split()[0]
        result=subprocess.run([sys.executable,'deploy/maintenance/provision_page_validation.py',
            '--application-login',app,'--validator-login',validator,'--schema',schema],
            env={**os.environ,'DATABASE_URL':self.repo.database_url},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        runtime=copy.copy(self.repo);runtime.database_url=make_conninfo(self.repo.database_url,user=app)
        with self.assertRaises(PermissionError):
            retire_jobs(runtime,'forged','Looks accepted',registration_id=self.registration,continuity_ids=self.proofs)
        with runtime.connection() as db,self.assertRaises(psycopg.errors.InsufficientPrivilege):
            db.execute("UPDATE ingestion_retirement_members SET outcome='retired'")
        self.assertEqual(self.jobs(),before)
