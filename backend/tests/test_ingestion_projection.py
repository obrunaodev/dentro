from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
import json
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from app.ingestion_facts import extract_page_facts
from app.ingestion_projection import dispatch_workspace_projections, project_workspace
from app.source_registry import SourceRegistry
from app.workspace_views import preliminary_workspaces
from platform_fixtures import configure_owner
from test_ingestion_facts import FactsAssertions
from test_ingestion_gazette import edition_pdf
import test_ingestion_contracts as contracts


class ProjectionAssertions:
    prepare = FactsAssertions.prepare
    record = FactsAssertions.record
    retain = FactsAssertions.retain
    job = FactsAssertions.job
    workspace = FactsAssertions.workspace
    pending = FactsAssertions.pending
    extracted = FactsAssertions.extracted

    def project(self, clock='2026-11-04T12:00:00-03:00'):
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_project'])
        self.assertEqual(project_workspace(self.repo, job, datetime.fromisoformat(clock)).outcome,
                         'workspace_projected')
        with self.repo.connection() as db:
            return json.loads(db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()[0])

    def test_accepted_roles_and_schedule_drive_currentness_and_revocation_rechecks(self):
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        workspace = self.project()
        self.assertEqual(workspace['catalog_decision']['inclusion'], 'active')
        self.assertEqual(workspace['catalog_decision']['stage'], 'registration_open')
        self.assertEqual(workspace['facts']['roles'][0]['regime'], 'statutory')
        publisher = SourceRegistry(self.repo).get(self.source)
        publisher['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(publisher, publisher['revision'], 'revoke projection authority')
        revoked = self.project()
        self.assertEqual(revoked['catalog_decision']['inclusion'], 'preliminary')
        self.assertEqual(revoked['catalog_decision']['reason'], 'official_identity_evidence_unavailable')
        self.assertEqual(revoked['facts']['roles'], [])

    def test_pending_supplementary_files_do_not_erase_verified_core_facts(self):
        from app.ingestion_admission import admit_record
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_resource_handoffs import materialize_resource
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        records = self.retain(*(self.record(native='supplement-' + str(index),
            document_url='https://publisher.example.org/journal/supplement-' + str(index) + '.pdf') for index in range(128)))
        for record in records:
            self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'admitted')
        body = edition_pdf([['Documento complementar do concurso publico.',
            'Este documento apresenta orientacoes administrativas sobre o atendimento ao candidato.',
            'As informacoes complementares descrevem os procedimentos para consulta dos documentos oficiais.']])
        with patch('app.ingestion_downloads.fetch', return_value=body):
            while (job := self.queue.claim(['ingestion_fetch'])) is not None:
                download_owned_resource(self.repo, job)
        while (job := self.queue.claim(['ingestion_materialize'])) is not None:
            materialize_resource(self.repo, job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 129)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 1)
        item = self.project()
        self.assertEqual(item['catalog_decision']['inclusion'], 'active')
        self.assertEqual(item['catalog_decision']['stage'], 'registration_open')
        from app.ingestion_extraction import reconcile_pdf
        while (job := self.queue.claim(['ingestion_reconcile'])) is not None:
            reconcile_pdf(self.repo, job)
        while (job := self.queue.claim(['ingestion_facts'])) is not None:
            extract_page_facts(self.repo, job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 129)
        item = self.project()
        self.assertEqual(item['catalog_decision']['inclusion'], 'active')
        self.assertEqual(item['catalog_decision']['stage'], 'registration_open')

    def test_operative_homologation_hides_active_discovery_but_preserves_details(self):
        self.extracted(lines=['Homologo o resultado final do concurso publico regido pelo Edital 01/2026.'])
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        item = self.project()
        self.assertEqual(item['catalog_decision']['inclusion'], 'excluded')
        self.assertEqual(item['catalog_decision']['stage'], 'finalized')
        with self.repo.connection() as db:
            db.execute("UPDATE contest_workspaces SET processing_state='excluded' WHERE id='workspace'")
        owner = configure_owner(self.repo, self.entry['definition'])
        preferences = self.repo.get_region_preferences(owner)
        self.assertEqual(preliminary_workspaces(self.repo, preferences)['items'], [])
        retained = preliminary_workspaces(self.repo, preferences, identity=item['id'])['items']
        self.assertEqual([row['id'] for row in retained], [item['id']])
        self.assertFalse(retained[0]['profile_analysis_allowed'])

    def test_revoked_finalization_does_not_leave_a_final_status(self):
        self.extracted(lines=['Homologo o resultado final do concurso publico regido pelo Edital 01/2026.'])
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(self.project()['status'], 'finalized')
        publisher = SourceRegistry(self.repo).get(self.source)
        publisher['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(publisher, publisher['revision'], 'revoke final evidence')
        result = self.project()
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['catalog_decision']['inclusion'], 'preliminary')

    def test_missing_role_facts_remain_preliminary_and_scope_is_required_for_dispatch(self):
        self.extracted(lines=['As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.'])
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(dispatch_workspace_projections(self.repo, {'unselected'}), [])
        workspace = self.project()
        self.assertEqual(workspace['catalog_decision']['inclusion'], 'preliminary')
        self.assertIn('it_roles', workspace['catalog_decision']['unknown_fields'])

    def test_homologation_stops_pending_deep_extraction_after_the_preview(self):
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_resource_handoffs import materialize_resource
        _, job = self.pending()
        body = edition_pdf([['Homologo o resultado final do concurso publico regido pelo Edital 01/2026.']] * 2)
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        self.assertEqual(reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile'])).outcome, 'checkpointed')
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        item = self.project()
        self.assertEqual(item['catalog_decision']['stage'], 'finalized')
        self.assertIsNone(self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM contest_resources').fetchone()[0], 'suppressed')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 1)

    def test_expired_global_deadline_suppresses_claimed_deep_work_without_a_cpu_turn(self):
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_resource_handoffs import materialize_resource
        _, job = self.pending()
        body = edition_pdf([['Concurso publico regido pelo Edital 01/2026. Quadro de cargos e vagas.',
            'As inscricoes serao realizadas no periodo de 02/09/2026 a 20/09/2026.']] * 2)
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        claimed = self.queue.claim(['ingestion_reconcile'])
        self.assertIsNotNone(claimed)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        item = self.project()
        self.assertEqual(item['catalog_decision']['stage'], 'registration_closed')
        self.assertEqual(item['catalog_decision']['inclusion'], 'excluded')
        with patch('app.ingestion_extraction.run_controlled_process') as child:
            self.assertEqual(reconcile_pdf(self.repo, claimed).outcome, 'suppressed')
            child.assert_not_called()
        with self.repo.connection() as db:
            association = db.execute('SELECT * FROM contest_resources').fetchone()
            self.assertEqual(association['state'], 'suppressed')
            self.assertEqual(association['applied_generation'], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT state FROM ingestion_subjects').fetchone()[0], 'waiting')


    def test_future_original_date_releases_deep_work_only_when_it_enters_the_window(self):
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_resource_handoffs import materialize_resource
        _, job = self.pending()
        lines = ['Quadro de cargos e vagas', 'Cargo: Analista de informatica',
            'Regime estatutario.', 'Local de trabalho: AA.',
            'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.']
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([lines] * 2)):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            row = db.execute("SELECT id,payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()
            payload = {**json.loads(row['payload']), 'original_published_at': '2026-11-06'}
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), row['id']))
            before = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        excluded = self.project()
        self.assertEqual(excluded['catalog_decision']['reason'], 'original_publication_after_clock')
        self.assertIsNone(self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_projection_requests SET desired_generation=desired_generation+1')
        active = self.project('2026-11-06T12:00:00-03:00')
        self.assertEqual(active['catalog_decision']['inclusion'], 'active')
        self.assertIsNotNone(self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            resumed = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            self.assertEqual(resumed['desired_generation'], before['desired_generation'])
            self.assertEqual(resumed['attempts'], before['attempts'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 1)

    def test_closed_contest_does_not_resume_from_a_later_schedule_without_reopening(self):
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            row = db.execute("SELECT id,payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()
            payload = {**json.loads(row['payload']), 'catalog_decision': {'stage': 'registration_closed'}}
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), row['id']))
            db.execute("UPDATE contest_resources SET state='suppressed',reason='contest_no_longer_current'")
        item = self.project()
        self.assertEqual(item['catalog_decision']['reason'], 'terminal_state_requires_reopening')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM contest_resources').fetchone()[0], 'suppressed')

    def test_explicit_reopening_resumes_retained_work_without_resetting_budgets(self):
        self.extracted(lines=['Quadro de cargos e vagas', 'Cargo: Analista de informatica',
            'Regime estatutario.', 'Local de trabalho: AA.',
            'Ficam reabertas as inscricoes do concurso publico regido pelo Edital 01/2026.',
            'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.'])
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            row = db.execute("SELECT id,payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()
            payload = {**json.loads(row['payload']), 'status': 'registration_closed',
                       'catalog_decision': {'stage': 'registration_closed'}}
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), row['id']))
            db.execute("UPDATE contest_resources SET state='suppressed',reason='contest_no_longer_current'")
            before = dict(db.execute('SELECT * FROM contest_resources').fetchone())
        item = self.project()
        self.assertEqual(item['catalog_decision']['inclusion'], 'active')
        self.assertEqual(item['status'], 'registration_open')
        with self.repo.connection() as db:
            after = dict(db.execute('SELECT * FROM contest_resources').fetchone())
        self.assertEqual(after['state'], 'idle')
        for field in ('desired_generation', 'applied_generation', 'attempts', 'max_attempts'):
            self.assertEqual(after[field], before[field])

    def test_homologation_update_keeps_its_remaining_official_pages_runnable(self):
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_resource_handoffs import materialize_resource
        _, job = self.pending()
        with self.repo.connection() as db:
            row = db.execute('SELECT workspace_id,url,metadata FROM workspace_documents').fetchone()
            metadata = json.loads(row['metadata'])
            metadata['units']['whole']['priority_reason'] = 'lifecycle'
            db.execute('UPDATE workspace_documents SET metadata=? WHERE workspace_id=? AND url=?',
                       (json.dumps(metadata), row['workspace_id'], row['url']))
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([
                ['Homologo o resultado final do concurso publico regido pelo Edital 01/2026.']] * 2)):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(self.project()['catalog_decision']['stage'], 'finalized')
        following = self.queue.claim(['ingestion_reconcile'])
        self.assertIsNotNone(following)
        self.assertEqual(reconcile_pdf(self.repo, following).outcome, 'succeeded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 2)

    def test_publication_requires_v2_owner_and_revocation_removes_the_snapshot_record(self):
        from app.catalog_projection import catalog_items, dispatch_catalog
        from app.ingestion_routes import set_route
        from app.snapshot import read_snapshot
        from app.worker import process_job
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        item = self.project()
        self.assertIsNone(self.repo.opportunity(item['id']))
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated publication fixture'})
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_projection_requests SET desired_generation=desired_generation+1 WHERE workspace_id=?', (item['id'],))
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_INCREMENTAL_CATALOG': '1'}):
            path = str(Path(folder) / 'catalog.json')
            self.project()
            self.assertEqual(catalog_items(self.repo)[0]['id'], item['id'])
            self.assertEqual(catalog_items(self.repo)[0]['lifecycle']['registration_closes_at'], '2026-11-20T23:59:59-03:00')
            self.assertEqual(self.repo.public_records()[0]['lifecycle']['stage'], 'registration_open')
            dispatch_catalog(self.repo, path, int(time.time()) + 60)
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['catalog_publish']), path), 'succeeded')
            self.assertEqual(read_snapshot(path)['items'][0]['id'], item['id'])
            publisher = SourceRegistry(self.repo).get(self.source)
            publisher['authority_status'] = 'rejected'
            SourceRegistry(self.repo).revise(publisher, publisher['revision'], 'revoke published evidence')
            self.project()
            dispatch_catalog(self.repo, path, int(time.time()) + 60)
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['catalog_publish']), path), 'succeeded')
            self.assertEqual(read_snapshot(path)['items'], [])

    def test_published_chat_uses_stored_v2_text_and_the_accounts_approved_profile(self):
        from app.ingestion_routes import set_route
        from starlette.requests import Request
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated chat fixture'})
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {
                'DENTRO_INCREMENTAL_CATALOG': '1', 'DENTRO_AGENT_ENABLED': '1', 'DENTRO_DATA_DIR': folder}):
            item = self.project()
            owner = configure_owner(self.repo, self.entry['definition'])
            self.repo.set_profile(owner, 'Perfil privado aprovado pelo titular')
            token = self.repo.login('fixture-owner', 'fixture-password')
            request = Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})
            from app import main
            def answer(question, documents, **options):
                source = next(document for document in documents if document['id'].startswith('workspace-'))
                return {'answer': 'Resposta de teste', 'citations': [{'document_id': source['id'], 'page': 1}]}
            with patch.object(main, 'REPO', self.repo), patch.object(main, 'answer_question', side_effect=answer) as model:
                library = main.catalog_documents(item['id'])
                self.assertTrue(library['items'][0]['id'].startswith('workspace-'))
                reply = main.chat(main.ChatRequest(question='Quais os cargos?', opportunity_id=item['id'], include_profile=True), request)
            self.assertTrue(reply['citations'][0]['source_url'].endswith('.pdf'))
            selected = model.call_args.args[1]
            self.assertTrue(any(document['id'] == 'profile' for document in selected))
            self.assertTrue(any('Analista de informatica' in page['text'] for document in selected for page in document['pages']))

    def test_cohort_rollback_publishes_restoration_and_reuses_completed_facts_on_resume(self):
        from app.catalog_projection import dispatch_catalog
        from app.ingestion_cutover import checkpoint_catalog, restore_catalog, resume_catalog
        from app.ingestion_routes import set_route
        from app.snapshot import read_snapshot
        from app.worker import process_job
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated cutover fixture'})
        domains = ['shared-resources', 'source:' + self.source, 'catalog-publication']

        def owners(mode):
            for domain in domains:
                with self.repo.connection() as db:
                    epoch = db.execute('SELECT epoch FROM ingestion_routes WHERE id=?', (domain,)).fetchone()[0]
                set_route(self.repo, domain, mode, epoch, {'reason': 'isolated rollback fixture'})

        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_INCREMENTAL_CATALOG': '1'}):
            path = str(Path(folder) / 'catalog.json')
            item = self.project()
            with self.repo.connection() as db:
                before = dict(db.execute('SELECT * FROM contest_resources').fetchone())
                pages = db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0]
                turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
            owners('paused')
            checkpoint_catalog(self.repo, 'cohort', [item['id']])
            owners('v2')
            with self.repo.connection() as db:
                db.execute("UPDATE catalog_records SET payload='{}' WHERE opportunity_id=?", (item['id'],))
                db.execute('UPDATE catalog_state SET revision=revision+10 WHERE id=1')
                previous_revision = db.execute('SELECT revision FROM catalog_state WHERE id=1').fetchone()[0]
            owners('paused')
            restored = restore_catalog(self.repo, 'cohort')
            self.assertGreater(restored['revision'], previous_revision)
            with self.repo.connection() as db:
                epoch = db.execute("SELECT epoch FROM ingestion_routes WHERE id='catalog-publication'").fetchone()[0]
            set_route(self.repo, 'catalog-publication', 'v2', epoch, {'reason': 'publish restored content only'})
            dispatch_catalog(self.repo, path, int(time.time()) + 60)
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['catalog_publish']), path), 'succeeded')
            self.assertEqual(read_snapshot(path)['items'][0]['title'], item['title'])
            owners('v2')
            resume_catalog(self.repo, 'cohort')
            rebuilt = self.project()
            self.assertEqual(rebuilt['catalog_decision']['inclusion'], 'active')
            with self.repo.connection() as db:
                self.assertEqual(dict(db.execute('SELECT * FROM contest_resources').fetchone()), before)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], pages)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
            self.assertIsNone(self.queue.claim(['ingestion_reconcile']))


class ProjectionSqliteTest(ProjectionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ProjectionPostgresTest(ProjectionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
