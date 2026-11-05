import json
import os
import unittest
from datetime import datetime

from app.ingestion_admission import admit_record
from app.ingestion_authority import publisher_scope
from app.ingestion_candidate_jobs import admit_candidate
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_facts import extract_page_facts
from app.ingestion_issuer_refresh import dispatch_issuer_refreshes
from app.ingestion_projection import dispatch_workspace_projections, project_workspace
from app.ingestion_routes import set_route
from app.source_registry import SourceRegistry
from test_ingestion_gazette import GazetteAssertions
import test_ingestion_contracts as contracts


class EmployerAssertions:
    prepare = GazetteAssertions.prepare
    act = GazetteAssertions.act
    run_turn = GazetteAssertions.run_turn

    def institution(self, name='Instituto Um', native='institution-one', state='AA', branch='executive'):
        registry = SourceRegistry(self.repo)
        candidate = {**self.entry, 'id': native, 'url': 'https://' + native + '.example.org/', 'label': name,
            'kind': 'institution', 'geography': {'jurisdiction': 'state', 'state': state, 'municipality_id': None},
            'branch': branch, 'definition': None}
        self.assertTrue(registry.discover(candidate))
        candidate = registry.get(native)
        candidate.update(authority_status='approved', authority_review={'reviewer_id': 1, 'evidence_url': candidate['url'],
            'verified_namespace': candidate['url'], 'verified_scope': publisher_scope(candidate), 'verified_institution': name})
        registry.revise(candidate, candidate['revision'], 'synthetic official institution evidence')
        return registry.get(native)

    def opening(self, issuer='Instituto Um', native='A1', notice='01/2026', day='04/11/2026'):
        return [f'BEGIN {native} {issuer}', f'Edital {notice}, de {day}.',
            'Estabelece as normas para a realizacao de concurso publico.', 'Quadro de cargos e vagas',
            'Cargo: Analista de informatica', 'Regime estatutario.', 'Local de trabalho: AA.',
            'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.', f'END {native}']

    def admit(self):
        self.run_turn()
        while job := self.queue.claim(['ingestion_admission']):
            admit_candidate(self.repo, job)
        with self.repo.connection() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'")]

    def project(self):
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        project_workspace(self.repo, self.queue.claim(['ingestion_project']), datetime.fromisoformat('2026-11-04T12:00:00-03:00'))
        with self.repo.connection() as db:
            return json.loads(db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()[0])

    def test_indexed_official_act_reaches_the_active_catalog_without_institution_downloads(self):
        self.prepare([self.opening()])
        self.institution()
        workspace, = self.admit()
        self.assertEqual(workspace['identity_state'], 'confirmed')
        self.assertEqual(workspace['institution'], 'Instituto Um')
        self.assertNotEqual(workspace['institution'], self.entry['label'])
        self.assertEqual(workspace['original_published_at'], '2026-11-04')
        self.assertEqual(workspace['identity_evidence']['original_publication']['page'], 1)
        self.assertEqual(workspace['identity_evidence']['employer']['registry_id'], 'institution-one')
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated official act publication'})
        current = self.project()
        self.assertEqual(current['catalog_decision']['stage'], 'registration_open')
        self.assertEqual(self.repo.opportunity(current['id'])['institution'], 'Instituto Um')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 1)

    def test_same_name_in_another_state_does_not_confirm_the_issuer(self):
        self.prepare([self.opening()])
        self.institution(state='BB')
        workspace, = self.admit()
        self.assertEqual(workspace['identity_state'], 'provisional')
        self.assertIsNone(workspace['institution_id'])

    def test_competing_verified_institutions_remain_ambiguous(self):
        self.prepare([self.opening()])
        self.institution()
        self.institution(native='another-institution')
        workspace, = self.admit()
        self.assertEqual(workspace['identity_state'], 'provisional')
        self.assertIsNone(workspace['institution_id'])

    def test_issuer_power_comes_from_the_institution_not_the_journal(self):
        self.prepare([self.opening(issuer='Tribunal Dois')])
        self.institution(name='Tribunal Dois', branch='judiciary')
        workspace, = self.admit()
        self.assertEqual(workspace['details']['branch'], 'judiciary')
        self.assertEqual(self.entry['branch'], 'executive')

    def test_one_organization_with_conflicting_verified_scopes_is_not_arbitrarily_selected(self):
        self.prepare([self.opening()])
        first = self.institution()
        second = self.institution(native='second-site', branch='judiciary')
        with self.repo.connection() as db:
            organization = db.execute('SELECT organization_id FROM ingestion_employer_names WHERE registry_id=?', (first['id'],)).fetchone()[0]
        second['institution_id'] = organization
        SourceRegistry(self.repo).revise(second, second['revision'], 'synthetic conflicting organization scope')
        workspace, = self.admit()
        self.assertEqual(workspace['identity_state'], 'provisional')

    def test_known_authorization_can_publish_with_it_roles_explicitly_unconfirmed(self):
        self.prepare([['BEGIN A1 Instituto Um', 'Portaria 17/2026.',
            'Fica autorizada a realizacao de concurso publico para provimento de cargos.', 'END A1']])
        self.institution()
        workspace, = self.admit()
        self.assertEqual(workspace['kind'], 'authorization')
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated authorization'})
        item = self.project()
        self.assertEqual(item['catalog_decision']['inclusion'], 'active')
        published = self.repo.opportunity(item['id'])
        self.assertEqual(published['role_status'], 'unconfirmed')
        self.assertIn('it_roles', item['catalog_decision']['unknown_fields'])

    def test_official_institution_listing_and_gazette_share_the_same_edition(self):
        from app.ingestion_registry import validate_reader_result
        from app.ingestion_storage import transaction
        from test_ingestion_admission import AdmissionAssertions
        self.prepare([self.opening()])
        institution = self.institution()
        original, = self.admit()
        institution['definition'] = {'url': institution['url'], 'label': institution['label'], 'adapter': 'json',
            'role': 'institution', 'jurisdiction': institution['jurisdiction'], 'branch': institution['branch'],
            'geography': institution['geography'], 'config': {'items_path': 'items',
                'record_mapping': {'id_path': 'id', 'kind': 'contest_candidate', 'end_path': 'end'},
                'fields': {key: key for key in ('title', 'url', 'institution', 'excerpt', 'published_at', 'original_published_at')}}}
        SourceRegistry(self.repo).revise(institution, institution['revision'], 'synthetic institution reader')
        self.entry = SourceRegistry(self.repo).get(institution['id'])
        self.source = institution['id']
        set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'isolated second publisher'})
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        record, = AdmissionAssertions.retain(self, {'id': 'one', 'title': 'Concurso publico - Edital 01/2026',
            'url': institution['url'] + 'concurso/1', 'institution': 'Instituto Um', 'excerpt': 'Concurso publico.',
            'published_at': '2026-11-04', 'original_published_at': '2026-11-04'})
        admit_record(self.repo, AdmissionAssertions.job(self, record))
        with self.repo.connection() as db:
            canonical = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0]
            self.assertEqual(canonical, original['id'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_record_links WHERE workspace_id=?', (canonical,)).fetchone()[0], 2)

    def test_newly_verified_institution_readmits_existing_records_once_without_a_new_crawl(self):
        self.prepare([self.opening()])
        old, = self.admit()
        self.assertEqual(old['identity_state'], 'provisional')
        self.assertEqual(dispatch_issuer_refreshes(self.repo, {self.source}), [])
        self.institution()
        self.assertEqual(dispatch_issuer_refreshes(self.repo, {'unselected'}), [])
        self.assertEqual(len(dispatch_issuer_refreshes(self.repo, {self.source})), 1)
        self.assertEqual(dispatch_issuer_refreshes(self.repo, {self.source}), [])
        admit_candidate(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            current = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (old['id'],)).fetchone()[0])
        self.assertEqual(current['identity_state'], 'confirmed')
        self.assertEqual(current['id'], old['id'])
        self.assertEqual(dispatch_issuer_refreshes(self.repo, {self.source}), [])

    def test_institution_revocation_retracts_its_gazette_catalog_without_refetching(self):
        self.prepare([self.opening()])
        institution = self.institution()
        self.admit()
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated revocation'})
        current = self.project()
        self.assertEqual(current['catalog_decision']['inclusion'], 'active')
        institution['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(institution, institution['revision'], 'revoke institution evidence')
        revoked = self.project()
        self.assertEqual(revoked['catalog_decision']['reason'], 'employing_institution_evidence_unavailable')
        self.assertEqual(revoked['catalog_decision']['inclusion'], 'preliminary')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 1)

    def test_amendment_date_does_not_become_the_original_opening_date(self):
        text = self.opening()
        text[1] = 'Retificacao do Edital 01/2026, de 04/11/2026.'
        self.prepare([text])
        self.institution()
        workspace, = self.admit()
        self.assertIsNone(workspace['original_published_at'])

    def test_issuer_refresh_advances_past_an_unresolved_record_with_a_bounded_batch(self):
        self.prepare([self.opening(issuer='Instituto Ausente'), self.opening(native='A2', notice='02/2026')])
        workspaces = self.admit()
        self.assertEqual(len(workspaces), 2)
        self.institution()
        jobs = []
        for _ in range(2):
            jobs.extend(dispatch_issuer_refreshes(self.repo, {self.source}, limit=1))
        self.assertEqual(len(jobs), 1)
        admit_candidate(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            states = [json.loads(row[0])['identity_state'] for row in db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'")]
        self.assertCountEqual(states, ['confirmed', 'provisional'])

    def test_recent_journal_does_not_revive_an_opening_outside_the_window(self):
        self.prepare([self.opening(notice='01/2015', day='04/11/2015')])
        self.institution()
        self.assertEqual(self.admit(), [])

    def test_directory_ancestor_revocation_invalidates_the_gazette_issuer_dependency(self):
        from app.ingestion_employers import employer_evidence_current, resolve_employer, retain_employer_dependencies
        from app.ingestion_storage import encode, transaction
        from test_ingestion_authority import AuthorityAssertions
        AuthorityAssertions.prepare(self)
        self.assertEqual(AuthorityAssertions.approve(self)['state'], 'approved')
        with transaction(self.repo) as db:
            employer = resolve_employer(db, {**self.parent, 'kind': 'gazette'},
                {'institution': 'Instituto de Pesquisa', 'field_evidence': {'institution': {'path': 'institution'}}})
            self.assertIsNotNone(employer)
            workspace = {'id': 'workspace', 'institution_id': employer['id'],
                         'identity_evidence': {'employer': employer['evidence']}}
            db.execute("UPDATE contest_workspaces SET payload=? WHERE id='workspace'", (encode(workspace),))
            retain_employer_dependencies(db, workspace)
            self.assertTrue(employer_evidence_current(db, workspace))
            self.assertIn(self.parent['id'], employer['evidence']['authority_sources'])
        parent = self.registry.get(self.parent['id'])
        parent['authority_status'] = 'rejected'
        self.registry.revise(parent, parent['revision'], 'revoke archived official directory')
        with transaction(self.repo) as db:
            self.assertFalse(employer_evidence_current(db, workspace))
            self.assertIsNotNone(db.execute("SELECT 1 FROM ingestion_projection_requests WHERE workspace_id='workspace'").fetchone())


class EmployersSqliteTest(EmployerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class EmployersPostgresTest(EmployerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
