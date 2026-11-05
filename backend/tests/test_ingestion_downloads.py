import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_downloads import download_owned_resource
from app.ingestion_fetch import request_fetch
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_routes import RouteChanged
from app.source_registry import SourceRegistry
from test_ingestion_admission import AdmissionAssertions
from test_ingestion_gazette import edition_pdf
import test_ingestion_contracts as contracts


class DownloadsAssertions:
    prepare = AdmissionAssertions.prepare
    record = AdmissionAssertions.record
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job
    workspace = AdmissionAssertions.workspace

    def pending(self, two=False):
        self.prepare()
        records = self.retain(self.record(document_url='https://cdn.example.net/783910.pdf'),
            *([self.record('another', document_url='https://cdn.example.net/783910.pdf')] if two else []))
        for record in records:
            admit_record(self.repo, self.job(record))
        return records, self.queue.claim(['ingestion_fetch'])

    def test_selected_repair_requires_current_document_permission(self):
        from app.ingestion_work import repair_association_jobs
        _, job = self.pending()
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico. Edital 01/2026.']])):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        with self.repo.connection() as db:
            association = db.execute('SELECT id FROM contest_resources').fetchone()['id']
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE job_key=?", ('contest_resource:' + association,))
        repair_association_jobs(self.repo, source_ids={'unselected'})
        self.assertEqual(self.queue.get('contest_resource:' + association)['state'], 'cancelled')
        repair_association_jobs(self.repo, source_ids={self.source})
        self.assertEqual(self.queue.get('contest_resource:' + association)['state'], 'queued')
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE job_key=?", ('contest_resource:' + association,))
            db.execute('UPDATE ingestion_resource_grants SET active=0')
        repair_association_jobs(self.repo, source_ids={self.source})
        self.assertEqual(self.queue.get('contest_resource:' + association)['state'], 'cancelled')

    def test_publisher_wait_does_not_create_fetch_executions(self):
        import time
        from app.worker import process_job
        _, job = self.pending()
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_http_hosts(host,blocked_until) VALUES (?,?)',
                       ('cdn.example.net', time.time() + 120))
        with patch('app.ingestion_downloads.fetch') as network:
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'waiting_publisher')
            network.assert_not_called()
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_fetch_executions').fetchone()[0], 0)
            stored = db.execute('SELECT state,attempts FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
        self.assertEqual(stored['state'], 'queued')
        self.assertEqual(stored['attempts'], 0)

    def test_repair_cursor_passes_blocked_prefix_and_revisits_repaired_evidence(self):
        from app.ingestion_work import repair_association_jobs
        self.prepare()
        records = self.retain(*(self.record(str(index), notice=f'{index}/2026',
            document_url='https://cdn.example.net/783910.pdf') for index in range(1, 4)))
        for record in records:
            admit_record(self.repo, self.job(record))
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico.']])):
            download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        with self.repo.connection() as db:
            associations = db.execute('SELECT id,workspace_id FROM contest_resources ORDER BY id').fetchall()
            self.assertEqual(len(associations), 3)
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE kind='ingestion_reconcile'")
            for association in associations[:2]:
                db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE workspace_id=?', (association['workspace_id'],))
        for index in range(3):
            self.assertEqual(repair_association_jobs(self.repo, limit=1, source_ids={self.source}), 1)
            with self.repo.connection() as db:
                cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='associations'").fetchone()['cursor']
            self.assertEqual(cursor, associations[index]['id'])
        self.assertEqual(self.queue.get('contest_resource:' + associations[2]['id'])['state'], 'queued')
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_resource_grants SET active=1 WHERE workspace_id=?', (associations[0]['workspace_id'],))
        repair_association_jobs(self.repo, limit=1, source_ids={self.source})
        self.assertEqual(self.queue.get('contest_resource:' + associations[0]['id'])['state'], 'queued')
        self.assertEqual(self.queue.get('contest_resource:' + associations[1]['id'])['state'], 'cancelled')

    def test_selected_repair_rebinds_owner_without_changing_input_generation_or_budget(self):
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_routes import set_route
        from app.ingestion_work import repair_association_jobs
        from app.worker import process_job
        _, job = self.pending()
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([
                ['Concurso publico. Instituto de Pesquisa. Edital 01/2026.', 'Quadro de cargos e vagas.',
                 'Cargo: Analista de informatica. Regime estatutario. Local de trabalho: AA.']])):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        old = self.queue.claim(['ingestion_reconcile'])
        with self.repo.connection() as db:
            before = dict(db.execute('SELECT * FROM contest_resources').fetchone())
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'cutover'})
        self.assertEqual(process_job(self.repo, self.queue, old, '/tmp/unused-ingestion-snapshot'), 'superseded')
        set_route(self.repo, 'source:' + self.source, 'v2', 2, {'reason': 'resume validated reader'})
        repair_association_jobs(self.repo, source_ids={self.source})
        with self.repo.connection() as db:
            current = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            self.assertEqual(current['desired_generation'], before['desired_generation'])
            self.assertEqual(current['input_fingerprint'], before['input_fingerprint'])
            self.assertEqual(current['attempts'], before['attempts'])
            self.assertEqual(json.loads(current['desired_input'])['_ingestion_fence']['routes']['source:' + self.source], 3)
        fresh = self.queue.claim(['ingestion_reconcile'])
        self.assertIsNotNone(fresh)
        self.assertEqual(reconcile_pdf(self.repo, fresh).outcome, 'succeeded')

    def test_download_is_byte_only_and_handoff_creates_one_reconciliation(self):
        _, job = self.pending(two=True)
        body = edition_pdf([['Concurso publico. Instituto de Pesquisa. Edital 01/2026.']])
        with patch('app.ingestion_downloads.fetch', return_value=body) as fetch:
            download_owned_resource(self.repo, job)
        self.assertEqual(fetch.call_count, 1)
        permission = fetch.call_args.kwargs['permission']
        self.assertEqual(permission['exact'], ['https://cdn.example.net/783910.pdf'])
        self.assertNotIn('https://cdn.example.net/', permission['roots'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 0)
        handoff = self.queue.claim(['ingestion_materialize'])
        self.assertIsNotNone(handoff)
        materialize_resource(self.repo, handoff)
        with self.repo.connection() as db:
            association = db.execute('SELECT desired_generation FROM contest_resources').fetchall()
            self.assertEqual([row[0] for row in association], [1])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_reconcile'").fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT desired_raw,applied_raw FROM ingestion_resource_handoffs').fetchone()[0], 1)

    def test_authority_revoked_during_download_cannot_commit_or_schedule_its_bytes(self):
        _, job = self.pending()

        def fetch(*args, **kwargs):
            registry = SourceRegistry(self.repo)
            entry = registry.get(self.source)
            entry['authority_status'] = 'rejected'
            registry.revise(entry, entry['revision'], 'revoked while downloading')
            return edition_pdf([['Concurso publico. Instituto de Pesquisa. Edital 01/2026.']])

        with patch('app.ingestion_downloads.fetch', side_effect=fetch), self.assertRaises(RouteChanged):
            download_owned_resource(self.repo, job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_materialize'").fetchone()[0], 0)

    def test_fenced_source_retargets_to_another_current_evidence_route(self):
        from app.ingestion_registry import bind_observed_channel
        from app.ingestion_routes import set_route
        from app.ingestion_storage import transaction
        from app.worker import process_job
        _, job = self.pending()
        old_source = self.source
        other_source = 'independent-source'
        set_route(self.repo, 'source:' + other_source, 'v2', 0, {'reason': 'second selected source'})
        with transaction(self.repo) as db:
            bind_observed_channel(db, other_source, {**self.entry['definition'], 'registry_id': self.entry['id']})
        self.source = other_source
        record, = self.retain(self.record('second-proof', document_url='https://cdn.example.net/783910.pdf'))
        admit_record(self.repo, self.job(record))
        set_route(self.repo, 'source:' + old_source, 'paused', 1, {'reason': 'source removed'})
        with patch('app.ingestion_downloads.fetch', side_effect=AssertionError('Fenced work must not download')):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'retargeted')
        replacement = self.queue.claim(['ingestion_fetch'])
        self.assertEqual(replacement['payload']['source_id'], other_source)
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico. Edital 01/2026.']])):
            self.assertEqual(process_job(self.repo, self.queue, replacement, '/unused/catalog.json'), 'succeeded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 1)

    def test_fenced_source_without_current_evidence_is_not_retargeted(self):
        from app.ingestion_routes import set_route
        from app.worker import process_job
        _, job = self.pending()
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'source removed'})
        with patch('app.ingestion_downloads.fetch', side_effect=AssertionError('No authorized download')):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'superseded')
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))

    def test_html_disguised_as_pdf_is_not_accepted_as_extraction_input(self):
        _, job = self.pending()
        with patch('app.ingestion_downloads.fetch', return_value=b'<html><main>Access denied</main></html>'), \
                self.assertRaisesRegex(ValueError, 'Expected a PDF'):
            download_owned_resource(self.repo, job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 0)

    def test_disk_pressure_yields_without_spending_download_attempt_or_blocking_stored_work(self):
        _, job = self.pending()
        with patch.dict('os.environ', {'DENTRO_DOWNLOAD_RESERVE_BYTES': str(10 ** 18)}), \
                patch('app.ingestion_downloads.fetch', side_effect=AssertionError('Storage pressure must defer before network')):
            result = download_owned_resource(self.repo, job)
        self.assertEqual(result.outcome, 'waiting_storage')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,attempts,last_error FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            self.assertEqual((row['state'], row['attempts'], row['last_error']), ('queued', 0, 'archive_disk_reserve'))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_fetch_executions').fetchone()[0], 0)

    def test_latest_refresh_coalesces_while_earlier_materialization_is_pending(self):
        _, job = self.pending()
        resource = job['payload']['resource_key']
        for index in range(3):
            with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([[f'Concurso publico. Edital 01/2026. Revisao {index}.']])):
                download_owned_resource(self.repo, job)
            if index < 2:
                request_fetch(self.repo, resource, self.source, 1, force=True)
                job = self.queue.claim(['ingestion_fetch'])
        handoff = self.queue.claim(['ingestion_materialize'])
        materialize_resource(self.repo, handoff)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_materialize'").fetchone()[0], 1)
            target = json.loads(db.execute('SELECT desired_input FROM contest_resources').fetchone()[0])
            self.assertEqual(target['raw_revision'], 3)

    def test_many_proofs_materialize_in_bounded_batches_with_one_continuation(self):
        _, job = self.pending()
        records = self.retain(*[self.record(str(index), document_url='https://cdn.example.net/783910.pdf') for index in range(35)])
        for record in records:
            admit_record(self.repo, self.job(record))
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico. Instituto de Pesquisa. Edital 01/2026.']])):
            download_owned_resource(self.repo, job)
        first = self.queue.claim(['ingestion_materialize'])
        self.assertEqual(materialize_resource(self.repo, first).outcome, 'continued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0], 32)
            self.assertEqual(db.execute('SELECT applied_raw FROM ingestion_resource_handoffs').fetchone()[0], 0)
        second = self.queue.claim(['ingestion_materialize'])
        self.assertEqual(second['id'], first['id'])
        self.assertEqual(materialize_resource(self.repo, second).outcome, 'materialized')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0], 36)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT applied_raw FROM ingestion_resource_handoffs').fetchone()[0], 1)

    def test_terminal_workspace_does_not_start_deep_work_when_download_finishes(self):
        records, job = self.pending()
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico. Instituto de Pesquisa. Edital 01/2026.']])):
            download_owned_resource(self.repo, job)
        workspace = self.workspace(records[0])
        payload = json.loads(workspace['payload'])
        payload['status'] = 'finalized'
        with self.repo.connection() as db:
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), workspace['id']))
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_documents').fetchone()[0], 1)

    def test_closed_workspace_cannot_download_previously_queued_original(self):
        records, job = self.pending()
        workspace = self.workspace(records[0])
        payload = {**json.loads(workspace['payload']), 'status': 'registration_closed'}
        with self.repo.connection() as db:
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), workspace['id']))
        with patch('app.ingestion_downloads.fetch') as fetch:
            self.assertEqual(download_owned_resource(self.repo, job).outcome, 'superseded')
            fetch.assert_not_called()
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'cancelled')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_fetch_executions').fetchone()[0], 0)

    def test_outside_window_cannot_use_an_old_closed_status_to_fetch_updates(self):
        records, job = self.pending()
        workspace = self.workspace(records[0])
        payload = {**json.loads(workspace['payload']), 'status': 'registration_closed',
                   'catalog_decision': {'inclusion': 'excluded', 'stage': 'outside_window'}}
        with self.repo.connection() as db:
            row = db.execute('SELECT metadata FROM workspace_documents').fetchone()
            metadata = json.loads(row['metadata'])
            metadata['units']['whole']['priority_reason'] = 'schedule'
            db.execute('UPDATE workspace_documents SET metadata=?', (json.dumps(metadata),))
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), workspace['id']))
        with patch('app.ingestion_downloads.fetch') as fetch:
            self.assertEqual(download_owned_resource(self.repo, job).outcome, 'superseded')
            fetch.assert_not_called()
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'cancelled')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_fetch_executions').fetchone()[0], 0)

    def test_closed_shared_grant_does_not_block_another_current_concurso(self):
        self.prepare()
        records = self.retain(self.record(document_url='https://cdn.example.net/783910.pdf'),
            self.record('another', notice='02/2026', document_url='https://cdn.example.net/783910.pdf'))
        for record in records:
            admit_record(self.repo, self.job(record))
        job = self.queue.claim(['ingestion_fetch'])
        workspace = self.workspace(records[0])
        payload = {**json.loads(workspace['payload']), 'status': 'registration_closed'}
        with self.repo.connection() as db:
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), workspace['id']))
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico.']])) as fetch:
            download_owned_resource(self.repo, job)
            fetch.assert_called_once()
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        with self.repo.connection() as db:
            associations = db.execute('SELECT workspace_id FROM contest_resources').fetchall()
        self.assertEqual(len(associations), 1)
        self.assertNotEqual(associations[0]['workspace_id'], workspace['id'])


class IngestionDownloadsTest(DownloadsAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionDownloadsPostgresTest(DownloadsAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
