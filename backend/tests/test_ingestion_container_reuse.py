"""Exercise incremental decisions against current archived ownership and processing scope."""
import hashlib
import json
import os
import unittest

from app.ingestion_container import request_container_inventory, scan_container
from app.ingestion_record_context import evidence_context
from app.ingestion_routes import RouteChanged, capture_routes
from app.ingestion_storage import transaction
from collectors.sources import archive_response
import test_ingestion_admission as admission
import test_ingestion_container as container
import test_ingestion_contracts as contracts
import test_ingestion_inspection as inspections


class ContainerReuseAssertions:
    prepare = inspections.InspectionAssertions.prepare
    record = inspections.InspectionAssertions.record
    candidate = inspections.InspectionAssertions.candidate
    run_inspection_fetch = inspections.InspectionAssertions.run_inspection_fetch
    retain = admission.AdmissionAssertions.retain
    job = admission.AdmissionAssertions.job

    def completed_container(self, count=17):
        links = ''.join(f'<a href="https://storage.example.org/{index}.pdf">Anexo {index}</a>' for index in range(count))
        container.ContainerAssertions.inspected(self, links)
        self.drain()
        with self.repo.connection() as db:
            self.initial = dict(db.execute('SELECT * FROM ingestion_container_scans').fetchone())
        return evidence_context(self.repo, self.source, self.initial['record_key'], self.initial['record_revision'])

    def drain(self):
        turns = 0
        while True:
            job = self.queue.claim(['ingestion_container'])
            if job is None:
                return turns
            scan_container(self.repo, job)
            turns += 1

    def refresh(self, context, links, workspace_change=None):
        inspection = {**context['inspection'], 'links': links}
        link_digest = hashlib.sha256(json.dumps(links, sort_keys=True).encode()).hexdigest()
        body = (f'<html><!-- {link_digest} --><main><h1>Concurso publico - Edital 01/2026</h1>' + ''.join(
            f'<a href="{link["url"]}">{link["title"]}</a>' for link in links) + '</main></html>').encode()
        digest = hashlib.sha256(body).hexdigest()
        from collectors.html_encoding import encoding_evidence
        inspection.update(sha256=digest, archive_key=archive_response('reuse_fixture', body, digest),
                          encoding_evidence=encoding_evidence(body))
        with transaction(self.repo) as db:
            db.execute('UPDATE ingestion_inspection_evidence SET payload=? WHERE source_id=? AND record_key=?',
                (json.dumps(inspection), self.source, context['record_key']))
            row = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (self.initial['workspace_id'],)).fetchone()
            workspace = json.loads(row['payload'])
            if workspace_change:
                workspace.update(workspace_change)
                db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(workspace), workspace['id']))
        context = evidence_context(self.repo, self.source, context['record_key'], context['record_revision'])
        with transaction(self.repo) as db:
            request_container_inventory(db, self.repo, context, workspace,
                capture_routes(db, ['shared-resources', 'source:' + self.source], 'v2'))
        return context

    def test_reordered_links_refresh_every_ordinal_without_new_downloads(self):
        context = self.completed_container(32)
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_hierarchy_grant_checks')
        context = self.refresh(context, list(reversed(context['inspection']['links'])))
        self.assertEqual(self.drain(), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 32)
            for row in db.execute('SELECT payload FROM ingestion_resource_grants').fetchall():
                proof = json.loads(row['payload'])['evidence']['inspection']
                self.assertEqual(proof['sha256'], context['inspection']['sha256'])
                self.assertEqual(proof['link'], context['inspection']['links'][proof['ordinal']])
            self.assertEqual(db.execute('''SELECT COUNT(*) FROM ingestion_resource_grants grant_row
                JOIN ingestion_hierarchy_grant_checks checked ON checked.grant_id=grant_row.id
                AND checked.record_revision=grant_row.record_revision''').fetchone()[0], 32)

    def test_changed_role_labels_require_new_relationship_turns(self):
        context = self.completed_container(17)
        links = [{**link, 'title': link['title'] + ' Cargo Analista de TI'} for link in context['inspection']['links']]
        self.refresh(context, links)
        self.assertEqual(self.drain(), 2)

    def test_foreign_notice_heading_cannot_reuse_previous_owned_decisions(self):
        from app.ingestion_permissions import require_resource_permission
        context = self.completed_container()
        links = [{**link, 'headings': ['Concurso publico - Edital 02/2026']} for link in context['inspection']['links']]
        self.refresh(context, links)
        self.assertEqual(self.drain(), 2)
        with transaction(self.repo) as db:
            scan = db.execute('SELECT scan_id FROM ingestion_container_contexts ORDER BY generation DESC LIMIT 1').fetchone()[0]
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_container_links WHERE scan_id=? AND state='unresolved'", (scan,)).fetchone()[0], 17)
            resource = db.execute('SELECT resource_key FROM ingestion_resource_grants LIMIT 1').fetchone()[0]
            with self.assertRaises(RouteChanged):
                require_resource_permission(db, {'context': {'ownership': 'container', 'permission': {
                    'workspace_id': self.initial['workspace_id'], 'resource_key': resource, 'unit_key': 'whole'}}})

    def test_closed_workspace_cannot_reuse_current_document_scope(self):
        context = self.completed_container()
        self.refresh(context, context['inspection']['links'], {'status': 'registration_closed',
            'catalog_decision': {'inclusion': 'excluded', 'stage': 'registration_closed'}})
        self.assertEqual(self.drain(), 2)
        with self.repo.connection() as db:
            scans = db.execute('SELECT id FROM ingestion_container_scans WHERE id<>?', (self.initial['id'],)).fetchall()
            self.assertEqual(len(scans), 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_container_links WHERE scan_id=? AND reason='contest_no_longer_current'", (scans[0]['id'],)).fetchone()[0], 17)

    def test_changed_institution_and_notice_require_new_qualification(self):
        context = self.completed_container()
        self.refresh(context, context['inspection']['links'], {'institution_id': 'other-official-institution', 'notice_id': '2/2026'})
        self.assertEqual(self.drain(), 2)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_container_links WHERE state='unresolved'").fetchone()[0], 17)

    def test_revoked_grant_is_requalified_instead_of_copied_inactive(self):
        context = self.completed_container()
        with self.repo.connection() as db:
            key = db.execute('SELECT id FROM ingestion_resource_grants ORDER BY id LIMIT 1').fetchone()[0]
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE id=?', (key,))
        context = self.refresh(context, context['inspection']['links'])
        self.assertEqual(self.drain(), 1)
        with self.repo.connection() as db:
            grant = db.execute('SELECT active,payload FROM ingestion_resource_grants WHERE id=?', (key,)).fetchone()
            self.assertEqual(grant['active'], 1)
            self.assertEqual(json.loads(grant['payload'])['evidence']['inspection']['sha256'], context['inspection']['sha256'])

    def test_revised_reader_requires_new_relationship_decisions(self):
        from app.ingestion_authority import qualified_definition, require_authority
        from app.ingestion_registry import reader_status, validate_reader_result
        from app.ingestion_storage import identity
        context = self.completed_container()
        entry = self.registry.get(self.source)
        entry['definition']['config']['request'] = {'user_agent': 'Dentro isolated reader revision test'}
        self.registry.revise(entry, entry['revision'], 'verified reader revision fixture')
        entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, entry, {'status': 'sample_validated', 'enumeration_verified': True})
            publisher = require_authority(db, self.source)
            reader = reader_status(db, self.source)
        definition = qualified_definition(publisher)
        context.update(publisher=publisher, definition=definition, reader_revision=reader['reader_revision'])
        context['inspection'].update(reader_revision=reader['reader_revision'], definition_hash=identity(definition))
        context = self.refresh(context, context['inspection']['links'])
        self.assertEqual(self.drain(), 2)
        with self.repo.connection() as db:
            for row in db.execute('SELECT payload FROM ingestion_resource_grants').fetchall():
                self.assertEqual(json.loads(row['payload'])['reader_revision'], reader['reader_revision'])

    def test_publisher_validation_metadata_and_cosmetic_workspace_fields_preserve_reuse(self):
        context = self.completed_container(32)
        entry = self.registry.get(self.source)
        entry['protocol_validation'] = {'status': 'sample_validated', 'checked_at': '2026-11-08T12:00:00Z',
                                        'endpoint_status': 200}
        self.registry.revise(entry, entry['revision'], 'protocol validation metadata fixture', next_check_at=12345)
        context = evidence_context(self.repo, self.source, context['record_key'], context['record_revision'])
        self.refresh(context, list(reversed(context['inspection']['links'])), {
            'title': 'Updated display title', 'details': {'ui_note': 'new'},
            'catalog_decision': {'inclusion': 'included', 'checked_at': '2026-11-08T12:00:00Z'}})
        self.assertEqual(self.drain(), 1)

    def test_legal_authority_scope_changes_do_not_share_a_qualification_signature(self):
        from copy import deepcopy
        from app.ingestion_container_reuse import container_signature
        context = self.completed_container(1)
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?',
                (self.initial['workspace_id'],)).fetchone()[0])
        old = container_signature(context, workspace)
        context = deepcopy(context)
        context['publisher']['branch'] = 'legislative'
        self.assertNotEqual(container_signature(context, workspace), old)

    def test_unqualified_partial_scan_gets_one_atomic_policy_handoff(self):
        from app.ingestion_listing import request_record_admission
        links = ''.join(f'<a href="https://storage.example.org/{index}.pdf">Anexo {index}</a>' for index in range(17))
        container.ContainerAssertions.inspected(self, links)
        job = self.queue.claim(['ingestion_container'])
        self.assertEqual(scan_container(self.repo, job).outcome, 'container_continued')
        old_scan = job['payload']['scan_id']
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_container_contexts WHERE scan_id=?', (old_scan,))
            db.execute('UPDATE worker_jobs SET attempts=3 WHERE id=?', (job['id'],))
            old_links = db.execute('SELECT COUNT(*) FROM ingestion_container_links WHERE scan_id=?', (old_scan,)).fetchone()[0]
        self.assertEqual(old_links, 16)
        with transaction(self.repo) as db:
            request_record_admission(db, self.repo, self.source, job['payload']['record_key'],
                job['payload']['record_revision'], job['payload']['_ingestion_fence'], 'current')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))
        old_job = self.queue.claim(['ingestion_container'])
        self.assertEqual(scan_container(self.repo, old_job).outcome, 'container_requalified')
        with self.repo.connection() as db:
            original = db.execute('SELECT state,attempts FROM worker_jobs WHERE id=?', (old_job['id'],)).fetchone()
            self.assertEqual(original['state'], 'succeeded')
            self.assertEqual(original['attempts'], old_job['attempts'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_links WHERE scan_id=?', (old_scan,)).fetchone()[0], 16)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_container' AND state='queued'").fetchone()[0], 1)
        self.assertEqual(self.drain(), 2)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 17)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 17)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_contexts').fetchone()[0], 1)

    def test_revoked_official_authority_prevents_reused_grants(self):
        context = self.completed_container()
        self.refresh(context, list(reversed(context['inspection']['links'])))
        entry = self.registry.get(self.source)
        entry['authority_status'] = 'pending'
        self.registry.revise(entry, entry['revision'], 'revoked fixture authority')
        with self.assertRaises(RouteChanged):
            self.drain()

    def test_changed_scope_after_first_turn_hands_off_incomplete_scan(self):
        context = self.completed_container()
        links = [{**link, 'title': link['title'] + ' Cargo Tecnico de TI'} for link in context['inspection']['links']]
        self.refresh(context, links)
        self.assertEqual(scan_container(self.repo, self.queue.claim(['ingestion_container'])).outcome, 'container_continued')
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (self.initial['workspace_id'],)).fetchone()
            payload = {**json.loads(row['payload']), 'status': 'registration_closed'}
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), self.initial['workspace_id']))
        self.assertEqual(self.drain(), 3)

    def pending_projection_container(self):
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_resource_handoffs import materialize_resource
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_facts import extract_page_facts
        from app.ingestion_projection import dispatch_workspace_projections
        from test_ingestion_gazette import edition_pdf
        from unittest.mock import patch
        links = '<a href="https://storage.example.org/0.pdf">Edital de abertura</a>' + ''.join(
            f'<a href="https://storage.example.org/{index}.pdf">Anexo {index}</a>' for index in range(1, 16))
        links += '<a href="https://storage.example.org/homologacao.pdf">Homologacao do resultado final</a>'
        container.ContainerAssertions.inspected(self, links)
        first = self.queue.claim(['ingestion_container'])
        self.assertEqual(scan_container(self.repo, first).outcome, 'container_continued')
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([[
                'Homologo o resultado final do concurso publico regido pelo Edital 01/2026.']])):
            download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        return first, self.queue.claim(['ingestion_project'])

    def apply_pending_projection(self, job):
        from datetime import datetime
        from app.ingestion_projection import project_workspace
        self.assertEqual(project_workspace(self.repo, job,
            datetime.fromisoformat('2026-11-04T12:00:00-03:00')).outcome, 'workspace_projected')

    def assert_closed_scope_handoff(self, original):
        from app.ingestion_listing import request_record_admission
        with transaction(self.repo) as db:
            request_record_admission(db, self.repo, self.source, original['payload']['record_key'],
                original['payload']['record_revision'], original['payload']['_ingestion_fence'], 'current')
            self.assertEqual(db.execute('SELECT cursor FROM ingestion_container_scans WHERE id=?',
                (original['payload']['scan_id'],)).fetchone()[0], 16)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_container' AND state='queued'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_resource_grants g JOIN linked_resources r ON r.resource_key=g.resource_key WHERE r.url='https://storage.example.org/homologacao.pdf'").fetchone()[0], 0)
        self.assertIsNone(self.queue.claim(['ingestion_admission']))
        self.assertEqual(self.drain(), 2)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_resource_grants g JOIN linked_resources r ON r.resource_key=g.resource_key WHERE r.url='https://storage.example.org/homologacao.pdf'").fetchone()[0], 1)
            owned = db.execute("SELECT COUNT(*) FROM ingestion_container_links l JOIN ingestion_container_contexts c ON c.scan_id=l.scan_id WHERE l.scan_id<>? AND l.state='owned'", (original['payload']['scan_id'],)).fetchone()[0]
            self.assertEqual(owned, 1)

    def test_real_projection_closure_requalifies_remaining_legal_update(self):
        from app.worker import process_job
        original, projection = self.pending_projection_container()
        self.apply_pending_projection(projection)
        job = self.queue.claim(['ingestion_container'])
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'container_requalified')
        self.assert_closed_scope_handoff(original)

    def test_projection_between_preflight_and_turn_gets_atomic_handoff(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        original, projection = self.pending_projection_container()
        connection = self.repo.connection
        fired = False
        owner = self

        class ConnectionProbe:
            def __init__(self, db):
                self.db, self.preflight_read = db, False

            def __getattr__(self, name):
                return getattr(self.db, name)

            def execute(self, sql, *args):
                result = self.db.execute(sql, *args)
                if sql.startswith('SELECT 1 FROM ingestion_container_contexts WHERE scan_id='):
                    self.preflight_read = True
                return result

        @contextmanager
        def boundary():
            nonlocal fired
            with connection() as db:
                probe = ConnectionProbe(db)
                yield probe
            if probe.preflight_read and not fired:
                fired = True
                owner.apply_pending_projection(projection)

        job = self.queue.claim(['ingestion_container'])
        with patch.object(self.repo, 'connection', boundary):
            self.assertEqual(scan_container(self.repo, job).outcome, 'container_requalified')
        self.assertTrue(fired)
        self.assert_closed_scope_handoff(original)

    def test_unchanged_excluded_metadata_preserves_completed_decision_reuse(self):
        context = self.completed_container(32)
        self.refresh(context, context['inspection']['links'], {'status': 'registration_closed',
            'catalog_decision': {'inclusion': 'excluded', 'stage': 'registration_closed'}})
        self.assertEqual(self.drain(), 2)
        context = evidence_context(self.repo, self.source, context['record_key'], context['record_revision'])
        self.refresh(context, list(reversed(context['inspection']['links'])), {'catalog_decision': {
            'inclusion': 'excluded', 'stage': 'registration_closed', 'reason': 'clock rechecked',
            'checked_at': '2026-11-08T12:00:00Z'}})
        self.assertEqual(self.drain(), 1)

    def test_untouched_scope_a_b_a_preserves_scan_identity(self):
        links = '<a href="https://storage.example.org/edital.pdf">Edital de abertura</a>'
        container.ContainerAssertions.inspected(self, links)
        first = self.queue.claim(['ingestion_container'])
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()
            initial = json.loads(row['payload'])
            closed = {**initial, 'status': 'registration_closed',
                      'catalog_decision': {'inclusion': 'excluded', 'stage': 'registration_closed'}}
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(closed), initial['id']))
        self.assertEqual(scan_container(self.repo, first).outcome, 'container_requalified')
        self.assertEqual(self.drain(), 1)
        context = evidence_context(self.repo, self.source, first['payload']['record_key'], first['payload']['record_revision'])
        with transaction(self.repo) as db:
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(initial), initial['id']))
            request_container_inventory(db, self.repo, context, initial, first['payload']['_ingestion_fence'])
        resumed = self.queue.claim(['ingestion_container'])
        self.assertIsNotNone(resumed)
        self.assertEqual(resumed['payload']['scan_id'], first['payload']['scan_id'])
        self.assertEqual(scan_container(self.repo, resumed).outcome, 'container_complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_container_links WHERE scan_id=? AND state='owned'",
                (first['payload']['scan_id'],)).fetchone()[0], 1)



class ContainerReuseSqliteTest(ContainerReuseAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository

    def test_upgrade_acknowledgement_failure_rolls_back_the_new_signed_scan(self):
        import psycopg
        links = ''.join(f'<a href="https://storage.example.org/{index}.pdf">Anexo {index}</a>' for index in range(17))
        container.ContainerAssertions.inspected(self, links)
        first = self.queue.claim(['ingestion_container'])
        scan_container(self.repo, first)
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_container_contexts WHERE scan_id=?', (first['payload']['scan_id'],))
            db.execute("""CREATE FUNCTION fail_upgrade_ack() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN IF OLD.kind='ingestion_container' AND NEW.state='succeeded' THEN
                RAISE EXCEPTION 'injected upgrade acknowledgement failure'; END IF; RETURN NEW; END $$""")
            db.execute('CREATE TRIGGER fail_upgrade_ack BEFORE UPDATE ON worker_jobs FOR EACH ROW EXECUTE FUNCTION fail_upgrade_ack()')
        job = self.queue.claim(['ingestion_container'])
        with self.assertRaisesRegex(psycopg.errors.RaiseException, 'injected upgrade acknowledgement failure'):
            scan_container(self.repo, job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_scans').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_contexts').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_links').fetchone()[0], 16)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_container'").fetchone()[0], 1)


    def test_signed_scope_handoff_ack_failure_rolls_back_new_policy_work(self):
        import psycopg
        links = ''.join(f'<a href="https://storage.example.org/{index}.pdf">Anexo {index}</a>' for index in range(17))
        container.ContainerAssertions.inspected(self, links)
        first = self.queue.claim(['ingestion_container'])
        scan_container(self.repo, first)
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()
            item = json.loads(row['payload'])
            item.update(status='registration_closed')
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(item), item['id']))
            db.execute("""CREATE FUNCTION fail_signed_handoff() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN IF OLD.kind='ingestion_container' AND NEW.state='succeeded' THEN
                RAISE EXCEPTION 'injected signed handoff acknowledgement failure'; END IF; RETURN NEW; END $$""")
            db.execute('CREATE TRIGGER fail_signed_handoff BEFORE UPDATE ON worker_jobs FOR EACH ROW EXECUTE FUNCTION fail_signed_handoff()')
        with self.assertRaisesRegex(psycopg.errors.RaiseException, 'injected signed handoff acknowledgement failure'):
            scan_container(self.repo, self.queue.claim(['ingestion_container']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_scans').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_contexts').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_container_links').fetchone()[0], 16)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_container'").fetchone()[0], 1)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ContainerReusePostgresTest(ContainerReuseAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
