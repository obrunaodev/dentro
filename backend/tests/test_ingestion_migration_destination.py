"""Evidence-backed queue migration assessments never authorize retirement."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from app.ingestion_admission import admit_record
from app.ingestion_migration_destination import assess_destination
from app.ingestion_migration_assessment import assess_candidate
from app.ingestion_queue_manifest import create_manifest, capture_batch, assess_duplicates
from app.ingestion_routes import set_route
from app.ingestion_work import begin_association, complete_association
from app.ingestion_storage import transaction
import test_ingestion_admission as admission
import test_ingestion_contracts as contracts


class DestinationAssertions:
    prepare = admission.AdmissionAssertions.prepare
    record = admission.AdmissionAssertions.record
    retain = admission.AdmissionAssertions.retain
    job = admission.AdmissionAssertions.job
    downloaded_record = admission.AdmissionAssertions.downloaded_record
    workspace = admission.AdmissionAssertions.workspace

    def setup_destination(self):
        self.prepare()
        record, resource = self.downloaded_record()
        with transaction(self.repo) as db:
            obs = db.execute('SELECT observation_id FROM discovery_record_observations WHERE source_id=? AND record_key=? ORDER BY revision DESC LIMIT 1', (self.source, record['record_key'])).fetchone()[0]
            for origin in ('origin-one', 'origin-two'):
                db.execute('INSERT INTO linked_resource_origins VALUES (?,?,?,?,?)', (origin, resource, obs, record['url'], record['url']))
            payload = json.dumps({'origin_key': 'origin-one', 'resource_key': resource})
            for name in ('legacy-candidate', 'legacy-kept'):
                db.execute("""INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at)
                    VALUES (?,?,'contest_attach',?,'queued',0,5,0,0)""", (name, name, payload))
            rows = {r['id']: dict(r) for r in db.execute("SELECT * FROM worker_jobs WHERE id IN ('legacy-candidate','legacy-kept')")}
        assessment = {'disposition': 'requires_destination_proof', 'retirement_authorized': False, 'candidate_id': 'legacy-candidate',
            'representative_id': 'legacy-kept', 'candidate_original': rows['legacy-candidate'],
            'representative_original': rows['legacy-kept'], 'payload': json.loads(payload)}
        return record, resource, assessment

    def test_current_evidence_maps_to_one_existing_destination_without_writes(self):
        record, resource, assessment = self.setup_destination()
        with self.repo.connection() as db:
            before = db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0]
            associations = db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0]
        result = assess_destination(self.repo, assessment)
        self.assertEqual(result['disposition'], 'destination_evidenced')
        self.assertFalse(result['retirement_authorized'])
        self.assertEqual(result['destination']['work'], 'queued')
        self.assertEqual(result, assess_destination(self.repo, assessment))
        self.assertEqual(result['destination']['resource_key'], resource)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], before)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], associations)
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE id='legacy-kept'")
        self.assertEqual(assess_destination(self.repo, assessment)['reason'], 'duplicate_rows_changed')

    def test_applied_generation_requires_durable_application(self):
        record, resource, assessment = self.setup_destination()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        complete_association(self.repo, job, execution['id'], {'verified': True})
        result = assess_destination(self.repo, assessment)
        self.assertEqual(result['disposition'], 'destination_evidenced')
        self.assertEqual(result['destination']['work'], 'applied')
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_applications WHERE association_id=?', (result['destination']['association_id'],))
        self.assertEqual(assess_destination(self.repo, assessment)['reason'], 'destination_missing_or_ambiguous')

    def test_wrong_institution_and_notice_are_not_valid_destinations(self):
        record, resource, assessment = self.setup_destination()
        with self.repo.connection() as db:
            row = db.execute('SELECT id,desired_input FROM contest_resources WHERE resource_key=?', (resource,)).fetchone()
        original = json.loads(row['desired_input'])
        for key in ('institution', 'notice_id'):
            target = json.loads(row['desired_input'])
            target['context'][key] = 'incorrect-identity'
            with self.repo.connection() as db:
                db.execute('UPDATE contest_resources SET desired_input=? WHERE id=?', (json.dumps(target), row['id']))
            self.assertEqual(assess_destination(self.repo, assessment)['reason'], 'destination_missing_or_ambiguous')
            with self.repo.connection() as db:
                db.execute('UPDATE contest_resources SET desired_input=? WHERE id=?', (json.dumps(original), row['id']))

    def test_exhausted_association_is_not_runnable(self):
        record, resource, assessment = self.setup_destination()
        with self.repo.connection() as db:
            db.execute('UPDATE contest_resources SET attempts=max_attempts WHERE resource_key=?', (resource,))
        self.assertEqual(assess_destination(self.repo, assessment)['reason'], 'destination_missing_or_ambiguous')

    def test_current_grant_and_authority_are_required(self):
        record, resource, assessment = self.setup_destination()
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE resource_key=?', (resource,))
        self.assertEqual(assess_destination(self.repo, assessment)['reason'], 'destination_missing_or_ambiguous')

    def test_independent_origin_survives_revocation_without_new_extraction(self):
        first, resource, assessment = self.setup_destination()
        second, = self.retain(self.record('another', document_url=first['document_url']))
        admit_record(self.repo, self.job(second))
        with transaction(self.repo) as db:
            obs = db.execute('SELECT observation_id FROM discovery_record_observations WHERE source_id=? AND record_key=? ORDER BY revision DESC LIMIT 1', (self.source, second['record_key'])).fetchone()[0]
            db.execute("UPDATE linked_resource_origins SET observation_id=? WHERE origin_key='origin-two'", (obs,))
            payload = json.dumps({'origin_key': 'origin-two', 'resource_key': resource})
            for name in ('other-candidate', 'other-kept'):
                db.execute("""INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at)
                    VALUES (?,?,'contest_attach',?,'queued',0,5,0,0)""", (name, name, payload))
            rows = {r['id']: dict(r) for r in db.execute("SELECT * FROM worker_jobs WHERE id IN ('other-candidate','other-kept')")}
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE record_key=?', (first['record_key'],))
            before = db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_reconcile'").fetchone()[0]
        other = {'disposition': 'requires_destination_proof', 'retirement_authorized': False,
            'candidate_id': 'other-candidate', 'representative_id': 'other-kept',
            'candidate_original': rows['other-candidate'], 'representative_original': rows['other-kept'],
            'payload': json.loads(payload)}
        self.assertEqual(assess_destination(self.repo, assessment)['reason'], 'destination_missing_or_ambiguous')
        result = assess_destination(self.repo, other)
        self.assertEqual(result['disposition'], 'destination_evidenced')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_reconcile'").fetchone()[0], before)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources WHERE resource_key=?', (resource,)).fetchone()[0], 1)

    def test_forged_duplicate_payload_and_unknown_origin_defer(self):
        record, resource, assessment = self.setup_destination()
        forged = {**assessment, 'payload': {'origin_key': 'origin-two', 'resource_key': resource}}
        self.assertEqual(assess_destination(self.repo, forged)['reason'], 'duplicate_pair_unproven')
        with transaction(self.repo) as db:
            db.execute("DELETE FROM linked_resource_origins WHERE origin_key='origin-one'")
        self.assertEqual(assess_destination(self.repo, assessment)['reason'], 'origin_resource_unproven')

    def test_manifest_to_paused_destination_remains_non_authorizing(self):
        record, resource, initial = self.setup_destination()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.sqlite'
            create_manifest(self.repo, path, 'fixture', 100)
            capture_batch(self.repo, path, 'fixture', limit=1000)
            assess_duplicates(path, 'fixture', limit=1000)
            set_route(self.repo, 'shared-resources', 'legacy', 1, {'reason': 'fixture'})
            set_route(self.repo, 'shared-resources', 'paused', 2, {'reason': 'fixture'})
            with self.repo.connection() as db:
                route = db.execute("SELECT epoch FROM ingestion_routes WHERE id='catalog-publication'").fetchone()
            before = route['epoch'] if route else 0
            set_route(self.repo, 'catalog-publication', 'legacy', before, {'reason': 'fixture'})
            set_route(self.repo, 'catalog-publication', 'paused', before + 1, {'reason': 'fixture'})
            routes = {'shared-resources': {'before': {'mode': 'legacy', 'epoch': 2}, 'after': {'mode': 'paused', 'epoch': 3}},
                'catalog-publication': {'before': {'mode': 'legacy', 'epoch': before + 1}, 'after': {'mode': 'paused', 'epoch': before + 2}}}
            result = assess_candidate(path, 'fixture', 'legacy-kept', initial['representative_original'], initial['candidate_original'], routes)
            self.assertEqual(result['disposition'], 'requires_destination_proof')
            destination = assess_destination(self.repo, result, allow_paused=True)
            self.assertEqual(destination['disposition'], 'destination_requires_rebinding')
            self.assertFalse(destination['retirement_authorized'])
            self.assertEqual(destination['proposed_provenance']['origin_key'], 'origin-one')

    def test_paused_route_only_proposes_rebinding_and_preserves_origin(self):
        record, resource, assessment = self.setup_destination()
        set_route(self.repo, 'shared-resources', 'paused', 1, {'reason': 'fixture'})
        with self.repo.connection() as db:
            row = db.execute("SELECT epoch FROM ingestion_routes WHERE id='catalog-publication'").fetchone()
        set_route(self.repo, 'catalog-publication', 'paused', row['epoch'] if row else 0, {'reason': 'fixture'})
        self.assertEqual(assess_destination(self.repo, assessment)['reason'], 'destination_missing_or_ambiguous')
        result = assess_destination(self.repo, assessment, allow_paused=True)
        self.assertEqual(result['disposition'], 'destination_requires_rebinding')
        self.assertFalse(result['retirement_authorized'])
        self.assertEqual(result['destination']['work'], 'queued_requires_rebinding')
        self.assertEqual(result['proposed_provenance']['origin_key'], 'origin-one')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT state FROM worker_jobs WHERE id='legacy-candidate'").fetchone()[0], 'queued')
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE resource_key=?', (resource,))
        self.assertEqual(assess_destination(self.repo, assessment, allow_paused=True)['reason'], 'destination_missing_or_ambiguous')

    def test_wrong_edition_and_superseded_route_defer(self):
        record, resource, assessment = self.setup_destination()
        with self.repo.connection() as db:
            row = db.execute('SELECT id,desired_input FROM contest_resources WHERE resource_key=?', (resource,)).fetchone()
            target = json.loads(row['desired_input'])
            target['context']['permission']['workspace_id'] = 'another-edition'
            db.execute('UPDATE contest_resources SET desired_input=? WHERE id=?', (json.dumps(target), row['id']))
        self.assertEqual(assess_destination(self.repo, assessment)['reason'], 'destination_missing_or_ambiguous')
        with self.repo.connection() as db:
            target['context']['permission']['workspace_id'] = self.workspace(record)['id']
            db.execute('UPDATE contest_resources SET desired_input=? WHERE id=?', (json.dumps(target), row['id']))
        set_route(self.repo, 'shared-resources', 'paused', 1, {'reason': 'fixture'})
        self.assertEqual(assess_destination(self.repo, assessment)['reason'], 'destination_missing_or_ambiguous')


class DestinationSqliteTest(DestinationAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class DestinationPostgresTest(DestinationAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
