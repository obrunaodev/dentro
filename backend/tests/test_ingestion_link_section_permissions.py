"""Fence historical over-broad inspected grants at download, text and apply boundaries."""
import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_downloads import download_owned_resource
from app.ingestion_permissions import require_resource_permission
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_routes import RouteChanged
from app.ingestion_storage import transaction
from app.ingestion_work import begin_association, complete_association
from app.ingestion_workspace_text import owned_text_batch
from test_ingestion_container_reuse import ContainerReuseAssertions
from test_ingestion_gazette import edition_pdf
from test_ingestion_admission import AdmissionAssertions
from app.ingestion_admission import admit_record
import test_ingestion_contracts as contracts


class SectionPermissionAssertions:
    prepare = ContainerReuseAssertions.prepare
    record = ContainerReuseAssertions.record
    candidate = ContainerReuseAssertions.candidate
    run_inspection_fetch = ContainerReuseAssertions.run_inspection_fetch
    completed_container = ContainerReuseAssertions.completed_container
    drain = ContainerReuseAssertions.drain
    refresh = ContainerReuseAssertions.refresh
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job

    def obsolete_faq(self, context, include_independent=False):
        links = [{**context['inspection']['links'][0], 'title': 'Constituição Estadual',
                  'headings': ['Concurso publico - Edital 01/2026', 'Perguntas frequentes']}]
        context = self.refresh(context, links)
        with self.repo.connection() as db:
            row = db.execute("SELECT id,payload FROM ingestion_resource_grants WHERE method='container'").fetchone()
            proof = json.loads(row['payload'])
            proof['evidence']['inspection'].update(sha256=context['inspection']['sha256'], ordinal=0, link=links[0])
            db.execute('UPDATE ingestion_resource_grants SET payload=? WHERE id=?', (json.dumps(proof), row['id']))
        if include_independent:
            record, = self.retain(self.record(native='independent', document_url=links[0]['url']))
            self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'admitted')
            with self.repo.connection() as db:
                self.independent_id = db.execute('SELECT id FROM ingestion_resource_grants WHERE record_key=?', (record['record_key'],)).fetchone()[0]
        return context, row['id']

    def materialized(self, lines=None):
        context = self.completed_container(1)
        lines = ['Concurso publico. Edital 01/2026.'] if lines is None else lines
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([lines])):
            download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        return context

    def test_queued_obsolete_faq_cannot_make_network_request(self):
        context = self.completed_container(1)
        self.obsolete_faq(context)
        job = self.queue.claim(['ingestion_fetch'])
        with patch('app.ingestion_downloads.fetch') as fetch:
            self.assertEqual(download_owned_resource(self.repo, job).outcome, 'superseded')
            fetch.assert_not_called()
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0], 'cancelled')

    def test_policy_change_during_network_fetch_cannot_commit_download(self):
        context = self.completed_container(1)
        def body_after_policy_change(*args, **kwargs):
            self.obsolete_faq(context)
            return edition_pdf([['Concurso publico. Edital 01/2026.']])
        with patch('app.ingestion_downloads.fetch', side_effect=body_after_policy_change):
            with self.assertRaises(RouteChanged):
                download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 0)

    def test_obsolete_faq_cannot_read_text_or_finish_a_leased_execution(self):
        context = self.materialized()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        self.obsolete_faq(context)
        with self.repo.connection() as db:
            association = dict(db.execute('SELECT * FROM contest_resources').fetchone())
        with self.assertRaises(RouteChanged):
            owned_text_batch(self.repo, association['workspace_id'], association['id'])
        with self.assertRaises(RouteChanged):
            complete_association(self.repo, job, execution['id'], {'obsolete': True})

    def test_rescan_preserves_forensics_revokes_only_inspected_grant_and_dirties_projection(self):
        context = self.completed_container(1)
        context, grant_id = self.obsolete_faq(context, include_independent=True)
        with self.repo.connection() as db:
            before = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                                (self.initial['workspace_id'],)).fetchone()[0]
        self.drain()
        with self.repo.connection() as db:
            active = {row['id']: row['active'] for row in db.execute('SELECT id,active FROM ingestion_resource_grants')}
            self.assertEqual(active[grant_id], 0)
            self.assertEqual(active[self.independent_id], 1)
            after = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                               (self.initial['workspace_id'],)).fetchone()[0]
            self.assertEqual(after, before + 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 2)
            independent = db.execute('SELECT resource_key,workspace_id FROM ingestion_resource_grants WHERE id=?', (self.independent_id,)).fetchone()
        with transaction(self.repo) as db:
            require_resource_permission(db, {'context': {'ownership': 'container', 'permission': {
                'workspace_id': independent['workspace_id'], 'resource_key': independent['resource_key'], 'unit_key': 'whole'}}})

    def test_policy_rescan_reprojects_previously_active_faq_facts_as_unconfirmed(self):
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_facts import extract_page_facts
        from test_ingestion_projection import ProjectionAssertions
        context = self.materialized(['Quadro de cargos e vagas', 'Cargo: Analista de informatica',
            'Regime estatutario.', 'Local de trabalho: AA.',
            'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.'])
        while (job := self.queue.claim(['ingestion_reconcile'])) is not None:
            reconcile_pdf(self.repo, job)
        while (job := self.queue.claim(['ingestion_facts'])) is not None:
            extract_page_facts(self.repo, job)
        active = ProjectionAssertions.project(self)
        self.assertEqual(active['catalog_decision']['inclusion'], 'active')
        self.assertTrue(active['facts']['roles'])
        self.obsolete_faq(context)
        self.drain()
        retracted = ProjectionAssertions.project(self)
        self.assertEqual(retracted['catalog_decision']['inclusion'], 'preliminary')
        self.assertEqual(retracted['facts']['roles'], [])
        with self.repo.connection() as db:
            self.assertGreater(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 0)



class SectionPermissionSqliteTest(SectionPermissionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class SectionPermissionPostgresTest(SectionPermissionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_inspected_permission_waits_for_workspace_before_locking_grant(self):
        import time
        from concurrent.futures import ThreadPoolExecutor
        from app.ingestion_permissions import _current_grant
        self.completed_container(1)
        with self.repo.connection() as db:
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants').fetchone())
        def permission():
            with transaction(self.repo) as db:
                return _current_grant(db, grant, {'ownership': 'container'})
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction(self.repo) as owner:
                owner.execute('SELECT id FROM contest_workspaces WHERE id=? FOR UPDATE', (grant['workspace_id'],)).fetchone()
                pid = owner.execute('SELECT pg_backend_pid()').fetchone()[0]
                future = pool.submit(permission)
                deadline = time.monotonic() + 5
                while not owner.execute('SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted AND ?=ANY(pg_blocking_pids(pid)))', (pid,)).fetchone()[0]:
                    if time.monotonic() >= deadline:
                        self.fail('Permission did not reach its workspace lock barrier')
                    time.sleep(0.01)
                owner.execute("SET LOCAL lock_timeout='2s'")
                owner.execute('SELECT id FROM ingestion_resource_grants WHERE id=? FOR UPDATE', (grant['id'],)).fetchone()
            self.assertTrue(future.result(timeout=10))
