import json
import os
import unittest
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_authority import publisher_scope
from app.ingestion_downloads import download_owned_resource
from app.ingestion_employers import employer_evidence_current
from app.ingestion_registry import validate_reader_result
from app.ingestion_routes import RouteChanged, set_route
from app.ingestion_storage import transaction
from app.source_registry import SourceRegistry
from app.worker import process_job
from test_ingestion_admission import AdmissionAssertions
from test_ingestion_container import ContainerAssertions
from test_ingestion_inspection import InspectionAssertions
import test_ingestion_contracts as contracts


TARGET = 'https://organizer.example.org/concursos/one'


class OrganizerAssertions:
    prepare = InspectionAssertions.prepare
    record = InspectionAssertions.record
    candidate = InspectionAssertions.candidate
    run_inspection_fetch = InspectionAssertions.run_inspection_fetch
    inspected = ContainerAssertions.inspected
    scan = ContainerAssertions.scan
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job

    def institution_link(self, label='Página da banca organizadora', target=TARGET):
        self.inspected(f'<a href="{target}">{label}</a>')
        self.assertEqual(self.scan(), 'container_complete')
        self.parent_source, self.parent_entry = self.source, self.entry
        with self.repo.connection() as db:
            self.parent_workspace = json.loads(db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()[0])

    def organizer(self):
        registry = SourceRegistry(self.repo)
        entry = {**self.parent_entry, 'id': 'organizer-one', 'kind': 'organizer',
            'label': 'Verified organizer', 'url': 'https://organizer.example.org/concursos', 'definition': None}
        self.assertTrue(registry.discover(entry))
        entry = registry.get(entry['id'])
        entry.update(authority_status='approved', authority_review={'reviewer_id': 1, 'evidence_url': entry['url'],
            'verified_namespace': entry['url'], 'verified_scope': publisher_scope(entry)})
        entry['definition'] = {**self.parent_entry['definition'], 'url': entry['url'], 'label': entry['label'],
            'role': 'organizer', 'allowed_hosts': ['organizer.example.org'], 'path_prefix': '/concursos'}
        registry.revise(entry, entry['revision'], 'synthetic organizer publisher approval')
        self.source, self.entry = entry['id'], registry.get(entry['id'])
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'isolated organizer reader'})

    def admit_organizer(self, **changes):
        record, = self.retain(self.record(url=changes.pop('url', TARGET), **changes))
        self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'admitted')
        with self.repo.connection() as db:
            row = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=? AND record_key=?',
                (self.source, record['record_key'])).fetchone()
            return json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (row['workspace_id'],)).fetchone()[0])

    def test_official_contest_link_joins_the_organizer_to_the_same_canonical_edition(self):
        self.institution_link()
        self.organizer()
        workspace = self.admit_organizer(document_url='https://storage.example.org/opening.pdf')
        self.assertEqual(workspace['id'], self.parent_workspace['id'])
        self.assertEqual(workspace['institution_id'], self.parent_workspace['institution_id'])
        self.assertEqual(workspace['identity_state'], 'confirmed')
        self.assertIn('organizer_link', workspace['identity_evidence']['employer'])
        with transaction(self.repo) as db:
            self.assertTrue(employer_evidence_current(db, workspace))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM contest_workspaces WHERE id<>'workspace'").fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_record_links WHERE workspace_id=?', (workspace['id'],)).fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 1)

    def test_a_publisher_approval_cannot_import_an_unlinked_contest_on_the_same_host(self):
        self.institution_link()
        self.organizer()
        workspace = self.admit_organizer(url='https://organizer.example.org/concursos/another',
            document_url='https://storage.example.org/unrelated.pdf')
        self.assertEqual(workspace['identity_state'], 'provisional')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 0)

    def test_reused_organizer_url_cannot_attach_another_edital_year_or_notice(self):
        self.institution_link()
        self.organizer()
        workspace = self.admit_organizer(notice='02/2026', document_url='https://storage.example.org/wrong-edition.pdf')
        self.assertEqual(workspace['identity_state'], 'provisional')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)

    def test_an_unrelated_external_link_is_not_organizer_evidence(self):
        self.institution_link(label='Notícia sobre o concurso')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_organizer_links').fetchone()[0], 0)
        self.organizer()
        self.assertEqual(self.admit_organizer()['identity_state'], 'provisional')

    def test_foreign_institution_on_the_same_link_is_not_silently_overridden(self):
        self.institution_link()
        self.organizer()
        self.assertEqual(self.admit_organizer(institution='Instituto Diferente')['identity_state'], 'provisional')

    def test_a_linked_page_with_an_unknown_listing_heading_can_receive_one_bounded_inspection(self):
        from app.ingestion_candidate_jobs import admit_candidate
        self.institution_link()
        self.organizer()
        record, = self.retain(self.record(url=TARGET, title='Publicação incompleta', excerpt='Consulte o conteúdo oficial.'))
        self.assertEqual(admit_candidate(self.repo, self.job(record)).outcome, 'waiting_inspection')
        page = b'<html><main><h1>Concurso publico - Edital 01/2026</h1></main></html>'
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_verified')
        self.assertEqual(admit_record(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'admitted')
        with self.repo.connection() as db:
            workspace = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=? AND record_key=?', (self.source, record['record_key'])).fetchone()[0]
        self.assertEqual(workspace, self.parent_workspace['id'])

    def test_an_unlinked_organizer_page_cannot_spend_an_inspection_fetch(self):
        from app.ingestion_candidate_jobs import admit_candidate
        self.institution_link()
        self.organizer()
        record, = self.retain(self.record(url=TARGET + '-unrelated', title='Publicação incompleta', excerpt='Consulte o conteúdo.'))
        self.assertEqual(admit_candidate(self.repo, self.job(record)).outcome, 'waiting_inspection')
        self.assertEqual(self.run_inspection_fetch(b''), ('inspection_incomplete', 0))
        with self.repo.connection() as db:
            budget = json.loads(db.execute('SELECT budget FROM discovery_records WHERE source_id=? AND record_key=?', (self.source, record['record_key'])).fetchone()[0])
        self.assertEqual(budget['page_fetches'], 0)

    def test_parent_inspection_revocation_fences_download_even_while_organizer_remains_approved(self):
        self.institution_link()
        self.organizer()
        workspace = self.admit_organizer(document_url='https://storage.example.org/opening.pdf')
        job = self.queue.claim(['ingestion_fetch'])
        self.assertIsNotNone(job)
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete' WHERE source_id=?", (self.parent_source,))
        with transaction(self.repo) as db:
            self.assertFalse(employer_evidence_current(db, workspace))
        with patch('app.ingestion_downloads.fetch', side_effect=AssertionError('Revoked relationship must not fetch')):
            with self.assertRaises(RouteChanged):
                download_owned_resource(self.repo, job)

    def test_linked_organizer_pdf_reaches_catalog_and_parent_revocation_retracts_it(self):
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_facts import extract_page_facts
        from app.ingestion_resource_handoffs import materialize_resource
        from test_ingestion_gazette import edition_pdf
        from test_ingestion_projection import ProjectionAssertions
        self.institution_link()
        self.organizer()
        workspace = self.admit_organizer(document_url='https://storage.example.org/opening.pdf')
        document = edition_pdf([['Quadro de cargos e vagas', 'Cargo: Analista de informatica',
            'Regime estatutario.', 'Local de trabalho: AA.',
            'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.']])
        with patch('app.ingestion_downloads.fetch', return_value=document) as transport:
            download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        self.assertNotIn('https://storage.example.org/', transport.call_args.kwargs['permission']['roots'])
        self.assertNotIn('https://organizer.example.org/', transport.call_args.kwargs['permission']['roots'])
        self.assertIn('https://storage.example.org/opening.pdf', transport.call_args.kwargs['permission']['exact'])
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated organizer publication'})
        current = ProjectionAssertions.project(self)
        self.assertEqual(current['catalog_decision']['stage'], 'registration_open')
        self.assertEqual(current['id'], self.parent_workspace['id'])
        self.assertEqual(self.repo.opportunity(workspace['id'])['institution'], 'Instituto de Pesquisa')
        parent = SourceRegistry(self.repo).get(self.parent_source)
        parent['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(parent, parent['revision'], 'revoke institutional organizer authority')
        revoked = ProjectionAssertions.project(self)
        self.assertEqual(revoked['catalog_decision']['inclusion'], 'preliminary')
        self.assertEqual(revoked['catalog_decision']['reason'], 'employing_institution_evidence_unavailable')

    def test_replaying_the_institution_link_after_organizer_admission_cannot_create_an_evidence_cycle(self):
        from app.ingestion_organizers import retain_organizer_link
        from app.ingestion_record_context import evidence_context
        self.institution_link()
        self.organizer()
        workspace = self.admit_organizer()
        parent = self.parent_workspace['identity_evidence']
        context = evidence_context(self.repo, parent['source_id'], parent['record_key'], parent['record_revision'])
        with transaction(self.repo) as db:
            link = context['inspection']['links'][0]
            retain_organizer_link(db, context, workspace, link, 0)
            proof = json.loads(db.execute('SELECT payload FROM ingestion_organizer_links').fetchone()[0])
            self.assertNotIn('organizer_link', proof['employer'])
            self.assertTrue(employer_evidence_current(db, workspace))

    def test_parent_revocation_during_fetch_prevents_retaining_organizer_inspection(self):
        self.institution_link()
        self.organizer()
        self.admit_organizer()
        def revoke(*args, **kwargs):
            with self.repo.connection() as db:
                db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete' WHERE source_id=?", (self.parent_source,))
            return b'<main><h1>Concurso publico - Edital 01/2026</h1></main>'
        with patch('app.ingestion_inspection.fetch', side_effect=revoke):
            outcome = process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection']), '/unused/catalog.json')
        self.assertEqual(outcome, 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_inspection_evidence WHERE source_id=?', (self.source,)).fetchone()[0], 0)

    def test_parent_revocation_before_inspection_cpu_does_not_launch_a_turn(self):
        self.institution_link()
        self.organizer()
        self.admit_organizer()
        self.assertEqual(self.run_inspection_fetch(b'<main><h1>Concurso publico - Edital 01/2026</h1></main>'), ('awaiting_inspection_cpu', 1))
        with self.repo.connection() as db:
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
            db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete' WHERE source_id=?", (self.parent_source,))
        outcome = process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json')
        self.assertEqual(outcome, 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)

    def test_bounded_organizer_inspection_inventories_only_the_linked_editions_files(self):
        self.institution_link()
        self.organizer()
        self.admit_organizer()
        body = (b'<html><main><h1>Concurso publico - Edital 01/2026</h1>'
            b'<a href="https://storage.example.org/own.pdf">Edital</a>'
            b'<a href="https://storage.example.org/foreign.pdf">Edital 02/2026</a></main></html>')
        self.assertEqual(self.run_inspection_fetch(body), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_verified')
        self.assertEqual(admit_record(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'admitted')
        self.assertEqual(self.scan(), 'container_complete')
        with self.repo.connection() as db:
            urls = [json.loads(row[0])['url'] for row in db.execute('SELECT payload FROM ingestion_resource_grants')]
            foreign = db.execute('SELECT state FROM ingestion_container_links WHERE url=?', ('https://storage.example.org/foreign.pdf',)).fetchone()[0]
        self.assertEqual(urls, ['https://storage.example.org/own.pdf'])
        self.assertEqual(foreign, 'unresolved')

    def test_bounded_organizer_inspection_can_supply_owned_document_links(self):
        self.institution_link()
        self.organizer()
        self.admit_organizer()
        body = b'<html><main><h1>Concurso publico - Edital 01/2026</h1><a href="https://storage.example.org/own.pdf">Edital</a></main></html>'
        self.assertEqual(self.run_inspection_fetch(body), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_verified')
        self.assertEqual(admit_record(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'admitted')
        self.assertEqual(self.scan(), 'container_complete')
        with self.repo.connection() as db:
            rows = db.execute('SELECT payload FROM ingestion_resource_grants').fetchall()
        self.assertEqual([json.loads(row['payload'])['url'] for row in rows], ['https://storage.example.org/own.pdf'])

    def test_revoked_institution_link_removes_organizer_inspection_from_chat_context(self):
        from app.ingestion_workspace_text import workspace_chat_documents, verify_workspace_evidence
        self.institution_link()
        self.organizer()
        workspace = self.admit_organizer()
        body = b'<main><h1>Concurso publico - Edital 01/2026</h1><p>Conteudo oficial da banca.</p></main>'
        self.assertEqual(self.run_inspection_fetch(body), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_verified')
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        self.assertIn(TARGET, [document['url'] for document in workspace_chat_documents(self.repo, workspace['id'])['documents']])
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete' WHERE source_id=?", (self.parent_source,))
        context = workspace_chat_documents(self.repo, workspace['id'])
        self.assertNotIn(TARGET, [document['url'] for document in context['documents']])
        self.assertTrue(context['partial'])
        with self.assertRaises(RouteChanged):
            verify_workspace_evidence(self.repo, workspace)

    def waiting_for_institution_link(self):
        from app.ingestion_candidate_jobs import admit_candidate
        self.inspected(f'<a href="{TARGET}">Página da banca organizadora</a>')
        self.parent_source, self.parent_entry = self.source, self.entry
        with self.repo.connection() as db:
            self.parent_workspace = json.loads(db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()[0])
        self.organizer()
        record, = self.retain(self.record(url=TARGET, title='Publicação incompleta', excerpt='Detalhes na página.'))
        self.assertEqual(admit_candidate(self.repo, self.job(record)).outcome, 'waiting_inspection')
        self.assertEqual(self.run_inspection_fetch(b''), ('inspection_incomplete', 0))
        organizer_source, organizer_entry = self.source, self.entry
        self.source, self.entry = self.parent_source, self.parent_entry
        self.assertEqual(self.scan(), 'container_complete')
        self.source, self.entry = organizer_source, organizer_entry
        return record

    def test_a_later_institution_link_reopens_blocked_inspection_without_resetting_its_budget(self):
        from app.ingestion_candidate_jobs import admit_candidate
        from app.ingestion_organizer_refresh import dispatch_organizer_refreshes
        record = self.waiting_for_institution_link()
        with self.repo.connection() as db:
            before = db.execute('SELECT budget FROM discovery_records WHERE source_id=? AND record_key=?', (self.source, record['record_key'])).fetchone()[0]
        self.assertEqual(dispatch_organizer_refreshes(self.repo, {'unselected'}), [])
        self.assertEqual(len(dispatch_organizer_refreshes(self.repo, {self.source}, limit=1)), 1)
        self.assertEqual(dispatch_organizer_refreshes(self.repo, {self.source}, limit=1), [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT budget FROM discovery_records WHERE source_id=? AND record_key=?', (self.source, record['record_key'])).fetchone()[0], before)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'waiting_inspection')
        self.assertEqual(self.run_inspection_fetch(b'<main><h1>Concurso publico - Edital 01/2026</h1></main>'), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_verified')
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=? AND record_key=?', (self.source, record['record_key'])).fetchone()[0], self.parent_workspace['id'])

    def test_unchanged_link_evidence_does_not_loop_a_failed_inspection(self):
        from app.ingestion_candidate_jobs import admit_candidate
        from app.ingestion_organizer_refresh import dispatch_organizer_refreshes
        self.waiting_for_institution_link()
        self.assertEqual(len(dispatch_organizer_refreshes(self.repo, {self.source})), 1)
        admit_candidate(self.repo, self.queue.claim(['ingestion_admission']))
        page = b'<main><h1>Concurso publico - Edital 01/2026</h1><p>Edital 02/2026.</p></main>'
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_incomplete')
        self.assertEqual(dispatch_organizer_refreshes(self.repo, {self.source}), [])

    def test_paused_source_cannot_readmit_a_record_even_with_new_relationship_evidence(self):
        from app.ingestion_organizer_refresh import dispatch_organizer_refreshes
        self.waiting_for_institution_link()
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'isolated paused organizer'})
        self.assertEqual(dispatch_organizer_refreshes(self.repo, {self.source}), [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT outcome FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0], 'inspection_incomplete')
        set_route(self.repo, 'source:' + self.source, 'v2', 2, {'reason': 'isolated explicit resume'})
        self.assertEqual(len(dispatch_organizer_refreshes(self.repo, {self.source})), 1)

    def test_single_page_organizer_reader_reuses_its_listing_archive_for_document_inventory(self):
        from app.ingestion_listing import request_listing, enumerate_listing
        self.institution_link()
        self.organizer()
        entry = SourceRegistry(self.repo).get(self.source)
        entry['definition'].update(adapter='html', url=TARGET, path_prefix='/concursos/one', config={
            'listing_tag': 'main', 'document': {'html_tag': 'main'}, 'record_reader': {'self_link': True,
                'record': {'tag': 'main'}, 'kind': 'contest_candidate', 'fields': {'title': {'tag': 'h1'}}}})
        SourceRegistry(self.repo).revise(entry, entry['revision'], 'synthetic finite organizer reader')
        self.entry = SourceRegistry(self.repo).get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.source})
        page = b'<main><h1>Concurso publico - Edital 01/2026</h1><a href="https://storage.example.org/one.pdf">Edital</a></main>'
        with patch('collectors.sources.fetch', return_value=page) as listing_transport:
            enumerate_listing(self.repo, self.queue.claim(['ingestion_listing']))
        self.assertEqual(listing_transport.call_count, 1)
        self.assertEqual(admit_record(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'admitted')
        with patch('app.ingestion_inspection.fetch', side_effect=AssertionError('The verified listing archive must be reused')):
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection']), '/unused/catalog.json'), 'awaiting_inspection_cpu')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_verified')
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        self.assertEqual(self.scan(), 'container_complete')
        with self.repo.connection() as db:
            budget = json.loads(db.execute('SELECT budget FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0])
            self.assertEqual(budget['page_fetches'], 0)
            self.assertEqual(budget['active_seconds'], 30)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 1)
            coverage = json.loads(db.execute('SELECT payload FROM ingestion_coverage WHERE channel_id=?', (self.entry['reader']['channel_id'],)).fetchone()[0])
            self.assertEqual(coverage['inventory_kind'], 'concurso_page')
            self.assertFalse(coverage['national_coverage_verified'])


class OrganizerSqliteTest(OrganizerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class OrganizerPostgresTest(OrganizerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_waiting_for_parent_evidence_does_not_hold_the_admission_pool(self):
        self.institution_link()
        self.organizer()
        record, = self.retain(self.record(url=TARGET))
        job = self.job(record)
        parent = self.parent_workspace['identity_evidence']
        with ThreadPoolExecutor(max_workers=1) as workers:
            with transaction(self.repo) as db:
                parent_pid = db.execute('SELECT pg_backend_pid()').fetchone()[0]
                db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=? FOR UPDATE',
                    (parent['source_id'], parent['record_key'])).fetchone()
                task = workers.submit(admit_record, self.repo, job)
                deadline, waiting = time.monotonic() + 5, False
                while time.monotonic() < deadline:
                    with self.repo.connection() as observer:
                        waiting = observer.execute('SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE ?=ANY(pg_blocking_pids(pid)))', (parent_pid,)).fetchone()[0]
                    if waiting:
                        break
                    time.sleep(.01)
                self.assertTrue(waiting, 'Organizer did not reach the locked parent evidence')
                with transaction(self.repo) as probe:
                    self.assertTrue(probe.execute('SELECT pg_try_advisory_xact_lock(74201946)').fetchone()[0],
                        'A blocked organizer must leave the admission pool available to its parent')
            self.assertEqual(task.result(timeout=10).outcome, 'admitted')
