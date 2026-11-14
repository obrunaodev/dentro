import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_container import link_relationship
from app.ingestion_downloads import download_owned_resource
from app.ingestion_permissions import require_resource_permission
from app.ingestion_routes import RouteChanged
from app.ingestion_storage import transaction
from app.worker import process_job
from test_ingestion_gazette import edition_pdf
from test_ingestion_inspection import InspectionAssertions
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts


class ContainerAssertions:
    prepare = InspectionAssertions.prepare
    record = InspectionAssertions.record
    candidate = InspectionAssertions.candidate
    run_inspection_fetch = InspectionAssertions.run_inspection_fetch
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job

    def inspected(self, links):
        self.candidate()
        page = ('<html><main><h1>Concurso publico - Edital 01/2026</h1>' + links + '</main></html>').encode()
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        cpu = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, cpu, '/unused/catalog.json'), 'inspection_verified')
        self.assertEqual(admit_record(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'admitted')

    def scan(self):
        job = self.queue.claim(['ingestion_container'])
        self.assertIsNotNone(job)
        return process_job(self.repo, self.queue, job, '/unused/catalog.json')

    def test_social_document_link_does_not_create_grant_or_fetch(self):
        self.inspected('<a href="https://www.youtube.com/edital.pdf">Edital 01/2026</a>')
        self.assertEqual(self.scan(), 'container_complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 0)

    def test_literal_files_are_incremental_scoped_and_not_dated_from_the_listing(self):
        self.inspected(''.join(f'<a href="https://storage.example.org/file-{index}.pdf">Anexo {index}</a>' for index in range(17)))
        self.assertEqual(self.scan(), 'container_continued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 16)
            self.assertEqual(db.execute('SELECT cursor FROM ingestion_container_scans').fetchone()[0], 16)
        self.assertEqual(self.scan(), 'container_complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 17)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM linked_resources').fetchone()[0], 18)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 17)
            metadata = json.loads(db.execute('SELECT metadata FROM workspace_documents LIMIT 1').fetchone()[0])
            self.assertIsNone(metadata['units']['whole']['published_at'])
            self.assertEqual(db.execute('SELECT state FROM ingestion_container_scans').fetchone()[0], 'complete')
        self.assertIsNone(self.queue.claim(['ingestion_container']))

    def test_navigation_and_unrelated_web_links_do_not_become_documents(self):
        from app.ingestion_container import unresolved_container_links
        self.inspected('<nav><a href="https://storage.example.org/menu.pdf">Menu</a></nav>'
            '<a href="https://www.youtube.com/watch?v=123">Video</a>'
            '<a href="https://storage.example.org/arquivo.pdf">Outros concursos</a>'
            '<a href="https://storage.example.org/edital.pdf">Edital</a>')
        self.assertEqual(self.scan(), 'container_complete')
        with self.repo.connection() as db:
            rows = db.execute('SELECT url,state FROM ingestion_container_links ORDER BY ordinal').fetchall()
            grants = db.execute('SELECT payload FROM ingestion_resource_grants').fetchall()
        self.assertEqual([row['state'] for row in rows], ['ignored', 'unresolved', 'owned'])
        self.assertEqual([json.loads(row['payload'])['url'] for row in grants], ['https://storage.example.org/edital.pdf'])
        with self.repo.connection() as db:
            workspace = db.execute('SELECT workspace_id FROM ingestion_container_scans').fetchone()[0]
        unresolved = unresolved_container_links(self.repo, workspace)
        self.assertEqual(unresolved['total'], 1)
        self.assertEqual(unresolved['items'][0]['url'], 'https://storage.example.org/arquivo.pdf')
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete'")
        self.assertEqual(unresolved_container_links(self.repo, workspace), {'total': 0, 'items': []})

    def test_closed_concurso_keeps_only_legal_update_downloads_and_extraction(self):
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_resource_handoffs import materialize_resource
        self.inspected('<a href="https://storage.example.org/original.pdf">Edital de abertura</a>'
            '<a href="https://storage.example.org/reopening.pdf">Reabertura de inscricoes</a>'
            '<a href="https://storage.example.org/final.pdf">Homologacao do resultado final</a>')
        with self.repo.connection() as db:
            row = db.execute("SELECT id,payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()
            workspace = {**json.loads(row['payload']), 'status': 'registration_closed',
                         'catalog_decision': {'inclusion': 'excluded', 'stage': 'registration_closed'}}
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(workspace), row['id']))
        self.assertEqual(self.scan(), 'container_requalified')
        self.assertEqual(self.scan(), 'container_complete')
        with self.repo.connection() as db:
            states = {row['url']: row['state'] for row in db.execute('SELECT url,state FROM ingestion_container_links').fetchall()}
        self.assertEqual(states['https://storage.example.org/original.pdf'], 'ignored')
        self.assertEqual(states['https://storage.example.org/reopening.pdf'], 'owned')
        self.assertEqual(states['https://storage.example.org/final.pdf'], 'owned')
        for _ in range(2):
            with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([[
                    'Concurso publico. Instituto de Pesquisa. Edital 01/2026.',
                    'Publicacao oficial referente ao concurso e suas disposicoes administrativas.']])):
                download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
            materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
            self.assertEqual(reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile'])).outcome, 'succeeded')
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))

    def test_current_inspection_is_required_before_file_download(self):
        from app.ingestion_account_status import account_ingestion_issues
        self.inspected('<a href="https://storage.example.org/edital.pdf">Edital</a>')
        self.scan()
        job = self.queue.claim(['ingestion_fetch'])
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete'")
        with patch('app.ingestion_downloads.fetch') as fetch:
            self.assertEqual(download_owned_resource(self.repo, job).outcome, 'superseded')
            fetch.assert_not_called()
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0], 'cancelled')
        issues = account_ingestion_issues(self.repo, [{'id': self.source, 'label': 'Official institution'}])
        self.assertEqual(issues['inspections']['total'], 1)

    def test_valid_file_downloads_and_revoked_container_fences_later_text_access(self):
        from app.ingestion_resource_handoffs import materialize_resource
        self.inspected('<a href="https://storage.example.org/edital.pdf">Edital</a>')
        self.scan()
        job = self.queue.claim(['ingestion_fetch'])
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico. Edital 01/2026.']])) as fetch:
            download_owned_resource(self.repo, job)
        self.assertIn('https://storage.example.org/edital.pdf', fetch.call_args.kwargs['permission']['exact'])
        self.assertNotIn('https://storage.example.org/', fetch.call_args.kwargs['permission']['roots'])
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        with transaction(self.repo) as db:
            target = json.loads(db.execute('SELECT desired_input FROM contest_resources').fetchone()[0])
            require_resource_permission(db, target)
            db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete'")
        with transaction(self.repo) as db, self.assertRaises(RouteChanged):
            require_resource_permission(db, target)

    def test_repeated_admission_does_not_repeat_a_complete_content_scan(self):
        self.inspected('<a href="https://storage.example.org/edital.pdf">Edital</a>')
        self.scan()
        with self.repo.connection() as db:
            row = db.execute("SELECT id,payload FROM worker_jobs WHERE kind='ingestion_admission' LIMIT 1").fetchone()
            db.execute("UPDATE worker_jobs SET state='queued' WHERE id=?", (row['id'],))
        self.assertEqual(admit_record(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'admitted')
        self.assertIsNone(self.queue.claim(['ingestion_container']))

    def test_already_identified_record_schedules_its_container_inspection(self):
        from app.ingestion_registry import validate_reader_result
        self.prepare()
        entry = self.registry.get(self.source)
        entry['definition']['config']['document'] = {'html_tag': 'main'}
        self.registry.revise(entry, entry['revision'], 'container reader fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        record, = self.retain(self.record())
        self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'admitted')
        page = b'<html><main><h1>Concurso publico - Edital 01/2026</h1><a href="anexo.pdf">Anexo I</a></main></html>'
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), 'inspection_verified')
        self.assertEqual(admit_record(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'admitted')
        self.assertEqual(self.scan(), 'container_complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 1)


class ContainerSqliteTest(ContainerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository

    def test_failed_link_write_keeps_the_previous_checkpoint(self):
        self.inspected(''.join(f'<a href="https://storage.example.org/{index}.pdf">Anexo {index}</a>' for index in range(3)))
        with self.repo.connection() as db:
            db.execute("CREATE TABLE link_failure_gate(enabled INTEGER)")
            db.execute("INSERT INTO link_failure_gate VALUES (1)")
            db.execute("""CREATE FUNCTION fail_second_link() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN IF NEW.ordinal=1 AND (SELECT enabled FROM link_failure_gate)=1 THEN
                RAISE EXCEPTION 'injected database boundary failure'; END IF; RETURN NEW; END $$""")
            db.execute('CREATE TRIGGER fail_second_link BEFORE INSERT ON ingestion_container_links FOR EACH ROW EXECUTE FUNCTION fail_second_link()')
        self.assertEqual(self.scan(), 'retry')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT cursor FROM ingestion_container_scans').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 1)
            db.execute('UPDATE link_failure_gate SET enabled=0')
            db.execute("UPDATE worker_jobs SET available_at=0 WHERE kind='ingestion_container'")
        self.assertEqual(self.scan(), 'container_complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 3)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ContainerPostgresTest(ContainerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository


class LinkRelationshipTest(unittest.TestCase):
    def test_social_platform_pdf_is_not_an_owned_document(self):
        link = {'url': 'https://www.youtube.com/edital.pdf', 'literal': 'https://www.youtube.com/edital.pdf',
            'title': 'Edital 01/2026', 'headings': []}
        self.assertEqual(link_relationship(link, '1/2026'), ('ignored', 'non_public_link'))

    def test_foreign_edition_is_unresolved_even_for_a_pdf(self):
        link = {'url': 'https://storage.example.org/edital.pdf', 'literal': '/edital.pdf',
            'title': 'Edital 02/2026', 'headings': ['Concurso publico - Edital 01/2026']}
        self.assertEqual(link_relationship(link, '1/2026'), ('unresolved', 'edition_relationship_unconfirmed'))
