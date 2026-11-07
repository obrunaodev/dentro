import json
import os
import unittest
import hashlib
from pathlib import Path
from unittest.mock import patch

from app.ingestion_admission import admit_record, admission_decision
from app.ingestion_candidate_jobs import admit_candidate
from app.ingestion_authority import publisher_scope
from app.ingestion_downloads import download_owned_resource
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_html import scoped_html_projection
from app.ingestion_issuer_followup import follow_gazette_issuer, workspace_issuer_followups
from app.ingestion_issuer_links import _competition_addresses, literal_lead_current
from app.ingestion_issuer_refresh import dispatch_issuer_refreshes
from app.ingestion_permissions import require_resource_permission
from app.ingestion_registry import validate_reader_result
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_routes import RouteChanged, set_route
from app.ingestion_storage import transaction
from app.source_registry import SourceRegistry
from app.source_agent import directory_candidate
from test_ingestion_admission import AdmissionAssertions
from test_ingestion_employers import EmployerAssertions
import test_ingestion_contracts as contracts


class IssuerFollowupAssertions:
    prepare = EmployerAssertions.prepare
    run_turn = EmployerAssertions.run_turn
    opening = EmployerAssertions.opening
    institution = EmployerAssertions.institution
    admit = EmployerAssertions.admit

    def followup(self):
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM ingestion_issuer_followups').fetchone()
        return json.loads(row['payload'])

    def directory(self, name, jurisdiction='state', state='AA'):
        payload = {'kind': 'directory', 'directory_id': name, 'jurisdiction': jurisdiction,
                   'state': state, 'municipality_id': None, 'branch': 'executive'}
        with self.repo.connection() as db:
            db.execute("INSERT INTO discovery_targets(id,payload,status) VALUES (?,?,'unresolved')",
                       ('directory:' + name, json.dumps(payload)))

    def ready_institution(self, name='Instituto Um', native='institution-one', route=True):
        institution = self.institution(name=name, native=native)
        institution['definition'] = {'url': institution['url'], 'label': institution['label'], 'adapter': 'json',
            'role': 'institution', 'jurisdiction': institution['jurisdiction'], 'branch': institution['branch'],
            'geography': institution['geography'], 'config': {'items_path': 'items',
                'record_mapping': {'id_path': 'id', 'kind': 'contest_candidate', 'end_path': 'end'},
                'fields': {key: key for key in ('title', 'url', 'institution', 'excerpt', 'published_at', 'original_published_at')}}}
        SourceRegistry(self.repo).revise(institution, institution['revision'], 'fixture listing reader')
        institution = SourceRegistry(self.repo).get(native)
        with transaction(self.repo) as db:
            validate_reader_result(db, institution, {'status': 'sample_validated', 'enumeration_verified': True})
        if route:
            set_route(self.repo, 'source:' + native, 'v2', 0, {'reason': 'isolated institution fixture'})
        return institution, {**institution['definition'], 'registry_id': native}

    def test_unknown_issuer_uses_only_due_matching_directories_and_coalesces(self):
        self.prepare([self.opening()])
        self.directory('matching')
        self.directory('other-state', state='BB')
        self.directory('other-jurisdiction', jurisdiction='federal', state=None)
        workspace, = self.admit()
        follow_gazette_issuer(self.repo, workspace, {})
        follow_gazette_issuer(self.repo, workspace, {})
        result = self.followup()
        self.assertEqual(result['reason'], 'issuer_unverified')
        self.assertEqual(result['directory_targets'], ['directory:matching'])
        self.assertEqual(workspace_issuer_followups(self.repo, workspace['id'])['items'], [result])
        self.assertEqual(workspace_issuer_followups(self.repo, 'unrelated-workspace')['items'], [])
        from app.workspace_views import preliminary_workspaces
        detail, = preliminary_workspaces(self.repo, {'configured': False}, identity=workspace['id'], retained=True)['items']
        self.assertEqual(detail['issuer_followups']['items'], [result])
        with self.repo.connection() as db:
            jobs = db.execute("SELECT job_key FROM worker_jobs WHERE kind='official_directory'").fetchall()
        self.assertEqual([row['job_key'] for row in jobs], ['official-directory:directory:matching'])

    def test_missing_directory_and_short_issuer_are_explicitly_unresolved(self):
        self.prepare([self.opening(issuer='IFMG')])
        self.institution(name='IFMG')
        workspace, = self.admit()
        self.assertIsNone(workspace['institution_id'])
        follow_gazette_issuer(self.repo, workspace, {})
        self.assertEqual(self.followup()['reason'], 'issuer_name_ambiguous')

    def test_no_matching_directory_is_not_reported_as_requested(self):
        self.prepare([self.opening()])
        workspace, = self.admit()
        follow_gazette_issuer(self.repo, workspace, {})
        self.assertEqual(self.followup()['reason'], 'no_configured_official_directory')

    def test_verified_issuer_requests_both_lanes_and_same_edition(self):
        self.prepare([self.opening()])
        institution, definition = self.ready_institution()
        other, other_definition = self.ready_institution(name='Instituto Diferente', native='other')
        original, = self.admit()
        selected = {institution['id']: definition, other['id']: other_definition}
        dispatch_issuer_refreshes(self.repo, {self.source}, selected=selected)
        dispatch_issuer_refreshes(self.repo, {self.source}, selected=selected)
        self.assertEqual(self.followup()['reason'], 'institution_listings_requested')
        with self.repo.connection() as db:
            requests = db.execute('SELECT source_id,lane,desired_generation FROM ingestion_listing_requests ORDER BY lane').fetchall()
        self.assertEqual([(row['source_id'], row['lane'], row['desired_generation']) for row in requests],
                         [('institution-one', 'current', 1), ('institution-one', 'historical', 1)])
        self.entry, self.source = institution, institution['id']
        record, = AdmissionAssertions.retain(self, {'id': 'one', 'title': 'Concurso publico - Edital 01/2026',
            'url': institution['url'] + 'concurso/1', 'institution': 'Instituto Um', 'excerpt': 'Concurso publico.',
            'published_at': '2026-11-04', 'original_published_at': '2026-11-04'})
        admit_record(self.repo, AdmissionAssertions.job(self, record))
        with self.repo.connection() as db:
            actual = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0]
            links = db.execute('SELECT COUNT(*) FROM workspace_record_links WHERE workspace_id=?', (actual,)).fetchone()[0]
        self.assertEqual(actual, original['id'])
        self.assertEqual(links, 2)

    def test_verified_institution_waits_for_selected_route(self):
        self.prepare([self.opening()])
        institution, definition = self.ready_institution(route=False)
        workspace, = self.admit()
        follow_gazette_issuer(self.repo, workspace, {})
        self.assertEqual(self.followup()['reason'], 'verified_institution_not_selected')
        follow_gazette_issuer(self.repo, workspace, {institution['id']: definition})
        self.assertEqual(self.followup()['reason'], 'institution_reader_or_route_not_ready')

    def test_competition_channel_with_same_verified_organization_is_followed(self):
        self.prepare([self.opening()])
        parent, _ = self.ready_institution(native='institution-home')
        channel, definition = self.ready_institution(native='institution-contests')
        with self.repo.connection() as db:
            organization = db.execute('SELECT organization_id FROM ingestion_employer_names WHERE registry_id=?',
                                      (parent['id'],)).fetchone()[0]
        channel['institution_id'] = organization
        SourceRegistry(self.repo).revise(channel, channel['revision'], 'fixture shared verified organization')
        workspace, = self.admit()
        follow_gazette_issuer(self.repo, workspace, {channel['id']: definition})
        self.assertEqual(self.followup()['reason'], 'institution_listings_requested')
        self.assertEqual(self.followup()['listings'][0]['source_id'], 'institution-contests')

    def test_unrelated_verified_issuer_never_receives_the_listing_request(self):
        self.prepare([self.opening(issuer='Instituto Ausente')])
        other, definition = self.ready_institution(name='Instituto Diferente', native='unrelated')
        workspace, = self.admit()
        follow_gazette_issuer(self.repo, workspace, {other['id']: definition})
        self.assertIsNone(workspace['institution_id'])
        self.assertEqual(self.followup()['reason'], 'no_configured_official_directory')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_listing_requests').fetchone()[0], 0)

    def test_equal_notice_numbers_from_different_issuers_do_not_merge(self):
        self.prepare([self.opening(issuer='Instituto Um') + self.opening(issuer='Instituto Dois', native='A2')])
        first, first_definition = self.ready_institution()
        second, second_definition = self.ready_institution(name='Instituto Dois', native='institution-two')
        workspaces = self.admit()
        self.assertEqual(len(workspaces), 2)
        self.assertEqual({workspace['notice_id'] for workspace in workspaces}, {'1/2026'})
        self.assertEqual(len({workspace['institution_id'] for workspace in workspaces}), 2)
        selected = {first['id']: first_definition, second['id']: second_definition}
        for workspace in workspaces:
            follow_gazette_issuer(self.repo, workspace, selected)
        with self.repo.connection() as db:
            followups = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM ingestion_issuer_followups')]
        self.assertEqual({item['listings'][0]['source_id'] for item in followups}, {'institution-one', 'institution-two'})

    def test_later_verified_issuer_is_readmitted_without_new_gazette_fetch(self):
        self.prepare([self.opening()])
        self.directory('matching')
        original, = self.admit()
        dispatch_issuer_refreshes(self.repo, {self.source}, selected={})
        self.assertEqual(self.followup()['reason'], 'issuer_unverified')
        institution, definition = self.ready_institution()
        self.assertEqual(len(dispatch_issuer_refreshes(self.repo, {self.source}, selected={institution['id']: definition})), 1)
        admit_candidate(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            current = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (original['id'],)).fetchone()[0])
        self.assertEqual(current['identity_state'], 'confirmed')
        self.assertEqual(self.followup()['reason'], 'institution_listings_requested')

    def test_archived_isolated_gazette_article_uses_full_hierarchy_and_owns_its_html(self):
        AdmissionAssertions.prepare(self)
        entry = self.registry.get(self.source)
        entry['kind'] = 'gazette'
        entry['url'] = 'https://www.in.gov.br/'
        entry['definition']['url'] = entry['url']
        entry['definition']['allowed_hosts'] = ['www.in.gov.br']
        entry['definition']['path_prefix'] = '/'
        entry['definition']['role'] = 'gazette'
        entry['definition']['config']['record_mapping']['kind'] = 'publication'
        entry['definition']['config']['document'] = {'isolated': True, 'html_class': 'texto-dou'}
        entry['authority_review']['verified_scope'] = publisher_scope(entry)
        entry['authority_review']['verified_namespace'] = entry['url']
        entry['authority_review']['evidence_url'] = entry['url']
        self.registry.revise(entry, entry['revision'], 'fixture isolated gazette article')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        name = 'Instituto Federal de Educação Ciência e Tecnologia de Minas Gerais'
        self.institution(name=name)
        archived_observation = json.loads((Path(__file__).parent / 'fixtures/ifmg-2026-dou-observation.json').read_text())
        self.assertIn('<span', archived_observation['excerpt'])
        record, = AdmissionAssertions.retain(self, {'id': 'ifmg-1077', **archived_observation})
        job = AdmissionAssertions.job(self, record)
        self.assertEqual(admit_candidate(self.repo, job).outcome, 'admitted')
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id<>?', ('workspace',)).fetchone()[0])
            grant = db.execute('SELECT * FROM ingestion_resource_grants').fetchone()
        self.assertEqual(workspace['notice_id'], '1077/2026')
        self.assertEqual(workspace['institution'], name)
        self.assertTrue(json.loads(grant['payload'])['evidence']['gazette_publication'])
        follow_gazette_issuer(self.repo, workspace, {})
        self.assertEqual(self.followup()['reason'], 'verified_institution_not_selected')
        body = (Path(__file__).parent / 'fixtures/ifmg-2026-dou-opening.html').read_bytes()
        directory = (Path(__file__).parent / 'fixtures/ifmg-2026-conarq-directory.html').read_bytes()
        self.assertEqual(hashlib.sha256(directory).hexdigest(), '5acf3d65eb6f4fcc8aef8a1251836ba7f4e933e64861d555f91fc30d139baf26')
        self.assertIn(name.encode(), directory)
        self.assertIn(b'http://www.ifmg.edu.br/portal', directory)
        digest = hashlib.sha256(body).hexdigest()
        self.assertEqual(digest, 'b0d79a77a76511d6eb2d91b6e3f7984b44243693ae40be8a34c7cce7246e43d7')
        with transaction(self.repo) as db:
            require_resource_permission(db, {'context': {'ownership': 'container', 'permission': {
                'workspace_id': workspace['id'], 'resource_key': grant['resource_key'], 'unit_key': 'whole'}}})
        with patch.dict(os.environ, {'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'}), \
                patch('app.ingestion_downloads.fetch', return_value=body), \
                patch('app.ingestion_downloads.reserve_publisher'):
            self.assertIsNotNone(download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch'])))
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        self.assertIsNotNone(reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile'])))
        with self.repo.connection() as db:
            version = db.execute('SELECT digest,archive_key FROM resource_versions WHERE resource_key=?', (grant['resource_key'],)).fetchone()
        self.assertEqual(version['digest'], digest)
        follow_gazette_issuer(self.repo, workspace, {})
        follow_gazette_issuer(self.repo, workspace, {})
        lead, = self.followup()['literal_site_leads']
        self.assertEqual(lead['url'], 'https://portal.concursos.ifmg.edu.br/')
        self.assertEqual(lead['authority'], 'pending')
        self.assertTrue(directory_candidate(SourceRegistry(self.repo).get(lead['source_id'])))
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='institution_discovery'").fetchone()[0], 1)
            target = json.loads(db.execute('SELECT payload FROM discovery_targets WHERE id=?', (lead['target_id'],)).fetchone()[0])
        self.assertTrue(literal_lead_current(self.repo, target))
        duplicate = self.institution(name=name, native='another-verified-issuer')
        self.assertFalse(literal_lead_current(self.repo, target))
        duplicate['authority_status'] = 'rejected'
        self.registry.revise(duplicate, duplicate['revision'], 'fixture ambiguous issuer revoked')
        self.assertTrue(literal_lead_current(self.repo, target))
        projection = scoped_html_projection(body, record['url'], {'html_class': 'texto-dou'})
        self.assertIn('INSTITUTO FEDERAL DE EDUCAÇÃO, CIÊNCIA E TECNOLOGIA DE MINAS GERAIS', projection['text'])
        self.assertIn('https://portal.concursos.ifmg.edu.br/', projection['text'])
        Path(os.environ['DENTRO_SOURCE_ARCHIVE'], version['archive_key']).write_bytes(b'tampered')
        self.assertFalse(literal_lead_current(self.repo, target))
        with self.repo.connection() as db:
            db.execute("INSERT INTO reference_datasets VALUES ('discovery_policy.json',?,'fixture') ON CONFLICT(name) DO UPDATE SET payload=excluded.payload",
                       (json.dumps({'failure_retry_seconds': 60}),))
        from app.source_discovery import discover_target
        job = self.queue.claim(['institution_discovery'])
        with patch('app.source_discovery._resume_websites', side_effect=AssertionError('Do not fetch stale leads')):
            outcome = discover_target(self.repo, lead['target_id'], job)
        self.assertEqual(outcome['reason'], 'gazette_lead_evidence_unavailable')
        follow_gazette_issuer(self.repo, workspace, {})
        self.assertEqual(self.followup()['literal_site_reason'], 'article_archive_unavailable')
        publisher = self.registry.get(self.source)
        publisher['authority_status'] = 'rejected'
        self.registry.revise(publisher, publisher['revision'], 'fixture authority revoked')
        with self.assertRaises(RouteChanged), transaction(self.repo) as db:
            require_resource_permission(db, {'context': {'ownership': 'container', 'permission': {
                'workspace_id': workspace['id'], 'resource_key': grant['resource_key'], 'unit_key': 'whole'}}})

    def test_literal_addresses_require_a_single_competition_context(self):
        lines = '\n'.join(['Siga no Instagram https://social.example.org/.',
            'O concurso pode ser acompanhado no portal https://instagram.com/example/.',
            'O concurso será publicado no endereço https://official.example.org/edital.pdf.',
            'Concurso público disponível no portal https://one.example.org/ e https://two.example.org/.',
            'O concurso será publicado no endereço https://official.example.org/.'])
        self.assertEqual(_competition_addresses(lines), [('https://official.example.org/',
            'O concurso será publicado no endereço https://official.example.org/.')])


class IssuerFollowupSqliteTest(IssuerFollowupAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IssuerFollowupPostgresTest(IssuerFollowupAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository


class RealInstitutionNameLimitTest(unittest.TestCase):
    def test_hidden_markup_does_not_supply_concurso_evidence(self):
        context = {'record': {'record_type': 'publication', 'title': 'Publicação',
                              'excerpt': '<script>concurso público</script>', 'url': 'https://publisher.example.org/act'},
                   'definition': {'config': {}, 'role': 'gazette'}}
        self.assertEqual(admission_decision(context)['reason'], 'specific_concurso_evidence_missing')
        context['record']['excerpt'] = None
        self.assertEqual(admission_decision(context)['reason'], 'specific_concurso_evidence_missing')
        context['record']['excerpt'] = 3
        with self.assertRaises(ValueError):
            admission_decision(context)

    def test_actual_portal_short_name_does_not_prove_the_full_issuer_name(self):
        from app.ingestion_institution_listing import acquire_institution_listing
        fixture = Path(__file__).parent / 'fixtures'
        root = 'https://portal.concursos.ifmg.edu.br/edital'
        entry = {'id': 'official-fixture', 'kind': 'institution', 'url': root,
            'label': 'Instituto Federal de Educação Ciência e Tecnologia de Minas Gerais',
            'jurisdiction': 'federal', 'branch': 'executive',
            'geography': {'jurisdiction': 'federal', 'state': None, 'municipality_id': None}}
        result = {'pages': [{'url': root}]}
        body = (fixture / 'ifmg-2026-official-directory.html').read_bytes()
        detail = (fixture / 'ifmg-2026-official-contest.html').read_bytes()
        ready = acquire_institution_listing(entry, body, {'max_pages': 3, 'request_timeout_seconds': 5},
                                            result, lambda *args, **kwargs: detail)
        self.assertFalse(ready)
        self.assertNotIn('proposed_definition', entry)
