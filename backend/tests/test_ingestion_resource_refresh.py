import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_downloads import download_owned_resource
from app.ingestion_resource_refresh import _refresh_resource, repair_source_refreshes, request_source_refresh
from app.ingestion_routes import capture_routes
from app.ingestion_storage import transaction
from app.worker import process_job
from test_ingestion_admission import AdmissionAssertions
from test_ingestion_gazette import edition_pdf
import test_ingestion_contracts as contracts


class ResourceRefreshAssertions:
    prepare = AdmissionAssertions.prepare
    record = AdmissionAssertions.record
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job
    workspace = AdmissionAssertions.workspace

    def add_document(self, name='one'):
        record, = self.retain(self.record(name, document_url='https://cdn.example.net/' + name + '.pdf'))
        admit_record(self.repo, self.job(record))
        return record

    def request_scan(self, force=True):
        with transaction(self.repo) as db:
            fence = capture_routes(db, ['shared-resources', 'source:' + self.source], 'v2')
            request_source_refresh(db, self.repo, self.source, datetime.now(timezone.utc).isoformat(), fence, force)

    def test_forced_refresh_rechecks_owned_document_without_a_new_listing_record(self):
        self.prepare()
        self.add_document()
        original = self.queue.claim(['ingestion_fetch'])
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico. Edital 01/2026.']])):
            download_owned_resource(self.repo, original)
        self.request_scan()
        scan = self.queue.claim(['ingestion_resource_refresh'])
        self.assertEqual(process_job(self.repo, self.queue, scan, '/unused/catalog.json'), 'resource_refresh_scheduled')
        following = self.queue.claim(['ingestion_fetch'])
        self.assertEqual(following['payload']['resource_key'], original['payload']['resource_key'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT desired_fetch FROM ingestion_resource_state WHERE resource_key=?',
                                        (original['payload']['resource_key'],)).fetchone()[0], 2)

    def test_completed_listing_automatically_schedules_current_document_refresh(self):
        from app.ingestion_listing import enumerate_listing, request_listing
        self.prepare()
        self.add_document()
        initial = self.queue.claim(['ingestion_fetch'])
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico. Edital 01/2026.']])):
            download_owned_resource(self.repo, initial)
        definition = {**self.entry['definition'], 'registry_id': self.entry['id']}
        request_listing(self.repo, self.source, definition, refresh_token=datetime.now(timezone.utc).isoformat())
        body = json.dumps({'items': [self.record('one', document_url='https://cdn.example.net/one.pdf')], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            enumerate_listing(self.repo, self.queue.claim(['ingestion_listing']))
        scan = self.queue.claim(['ingestion_resource_refresh'])
        self.assertIsNotNone(scan)
        self.assertEqual(process_job(self.repo, self.queue, scan, '/unused/catalog.json'), 'resource_refresh_scheduled')
        self.assertEqual(self.queue.claim(['ingestion_fetch'])['payload']['resource_key'], initial['payload']['resource_key'])

    def test_scan_checks_at_most_sixteen_distinct_resources_per_delivery(self):
        self.prepare()
        rows = [self.record(str(number), document_url='https://cdn.example.net/' + str(number) + '.pdf') for number in range(17)]
        for record in self.retain(*rows):
            admit_record(self.repo, self.job(record))
        self.request_scan(force=False)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_resource_refresh']), '/unused/catalog.json'), 'continued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_refresh_seen').fetchone()[0], 16)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_resource_refresh']), '/unused/catalog.json'), 'resource_refresh_scheduled')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_refresh_seen').fetchone()[0], 17)

    def test_replayed_resource_checkpoint_does_not_force_a_second_fetch(self):
        self.prepare()
        self.add_document()
        self.request_scan()
        job = self.queue.claim(['ingestion_resource_refresh'])
        with self.repo.connection() as db:
            scan = dict(db.execute('SELECT * FROM ingestion_resource_refresh_scans WHERE source_id=?', (self.source,)).fetchone())
            resource = db.execute('SELECT resource_key FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchone()[0]
        _refresh_resource(self.repo, job, scan, resource)
        _refresh_resource(self.repo, job, scan, resource)
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'resource_refresh_scheduled')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_refresh_seen').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT desired_fetch FROM ingestion_resource_state WHERE resource_key=?', (resource,)).fetchone()[0], 2)

    def test_new_refresh_waits_for_current_scan_and_coalesces(self):
        self.prepare()
        self.add_document()
        self.request_scan()
        job = self.queue.claim(['ingestion_resource_refresh'])
        self.request_scan()
        self.request_scan()
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'continued')
        with self.repo.connection() as db:
            scan = db.execute('SELECT * FROM ingestion_resource_refresh_scans').fetchone()
            self.assertEqual((scan['desired_generation'], scan['applied_generation'], scan['active_generation']), (3, 1, 3))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_resource_refresh']), '/unused/catalog.json'), 'resource_refresh_scheduled')
        with self.repo.connection() as db:
            scan = db.execute('SELECT * FROM ingestion_resource_refresh_scans').fetchone()
            self.assertEqual((scan['desired_generation'], scan['applied_generation']), (3, 3))

    def test_repair_only_requeues_selected_sources_and_preserves_exhausted_failures(self):
        self.prepare()
        self.request_scan()
        key = 'source_resource_refresh:' + self.source
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE job_key=?", (key,))
        self.assertEqual(repair_source_refreshes(self.repo, []), [])
        self.assertEqual(self.queue.get(key)['state'], 'cancelled')
        self.assertEqual(len(repair_source_refreshes(self.repo, [self.source])), 1)
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead' WHERE job_key=?", (key,))
        self.assertEqual(repair_source_refreshes(self.repo, [self.source]), [])
        self.assertEqual(self.queue.get(key)['state'], 'dead')
        self.request_scan()
        self.assertEqual(self.queue.get(key)['state'], 'queued')

    def test_finalized_concurso_does_not_request_another_document_download(self):
        self.prepare()
        record = self.add_document()
        initial = self.queue.claim(['ingestion_fetch'])
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico. Edital 01/2026.']])):
            download_owned_resource(self.repo, initial)
        workspace = self.workspace(record)
        payload = json.loads(workspace['payload'])
        payload['status'] = 'finalized'
        with self.repo.connection() as db:
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), workspace['id']))
        self.request_scan()
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_resource_refresh']), '/unused/catalog.json'), 'resource_refresh_scheduled')
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))

    def test_terminal_proofs_continue_before_recording_a_complete_disposition(self):
        self.prepare()
        rows = [self.record(str(number), document_url='https://cdn.example.net/shared.pdf') for number in range(33)]
        records = self.retain(*rows)
        for record in records:
            admit_record(self.repo, self.job(record))
        workspace = self.workspace(records[0])
        payload = json.loads(workspace['payload'])
        payload['status'] = 'finalized'
        with self.repo.connection() as db:
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), workspace['id']))
        self.request_scan()
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_resource_refresh']), '/unused/catalog.json'), 'continued')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_resource_refresh']), '/unused/catalog.json'), 'resource_refresh_scheduled')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_refresh_gaps').fetchone()[0], 0)

    def test_revoked_authority_creates_gap_without_requesting_a_download(self):
        self.prepare()
        self.add_document()
        initial = self.queue.claim(['ingestion_fetch'])
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico. Edital 01/2026.']])):
            download_owned_resource(self.repo, initial)
        self.request_scan()
        entry = self.registry.get(self.source)
        entry['authority_status'] = 'rejected'
        self.registry.revise(entry, entry['revision'], 'revoked source fixture')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_resource_refresh']), '/unused/catalog.json'), 'resource_refresh_scheduled')
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT reason FROM ingestion_resource_refresh_gaps').fetchone()[0], 'current_permission_unavailable')


class ResourceRefreshSqliteTest(ResourceRefreshAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ResourceRefreshPostgresTest(ResourceRefreshAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
