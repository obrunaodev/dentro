"""Inventory relationships must follow retained current official evidence."""
from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
import os
import unittest

from test_ingestion_employers import EmployerAssertions
from test_ingestion_organizers import OrganizerAssertions
import test_ingestion_contracts as contracts


class InventoryGazetteAssertions:
    prepare = EmployerAssertions.prepare
    act = EmployerAssertions.act
    run_turn = EmployerAssertions.run_turn
    institution = EmployerAssertions.institution
    opening = EmployerAssertions.opening
    admit = EmployerAssertions.admit
    def test_gazette_relationship_is_tied_to_the_confirmed_issuer(self):
        from app.ingestion_inventory_relationships import publisher_relationships
        self.prepare([self.opening()])
        institution = self.institution()
        self.admit()
        roles = publisher_relationships(self.repo, institution['id'])
        self.assertEqual(roles['gazette']['state'], 'evidenced')
        self.assertEqual(roles['gazette']['items'][0]['publisher_id'], self.source)
        self.assertEqual(len(roles['gazette']['items'][0]['sha256']), 64)
        self.assertEqual(roles['organizer']['state'], 'unknown')
        institution['authority_status'] = 'rejected'
        from app.source_registry import SourceRegistry
        SourceRegistry(self.repo).revise(institution, institution['revision'], 'revoked')
        self.assertEqual(publisher_relationships(self.repo, institution['id'])['gazette']['state'], 'unknown')


    def test_authorization_with_confirmed_employer_can_evidence_a_gazette(self):
        from app.ingestion_inventory_relationships import publisher_relationships
        self.prepare([['BEGIN A1 Instituto Um', 'Portaria 17/2026.',
            'Fica autorizada a realizacao de concurso publico para provimento de cargos.', 'END A1']])
        institution = self.institution()
        workspace, = self.admit()
        self.assertEqual(workspace['identity_state'], 'provisional')
        self.assertIsNotNone(workspace['institution_id'])
        self.assertEqual(publisher_relationships(self.repo, institution['id'])['gazette']['state'], 'evidenced')

    def test_revoked_gazette_and_unrelated_institution_are_not_relationships(self):
        from app.ingestion_inventory_relationships import publisher_relationships
        from app.source_registry import SourceRegistry
        self.prepare([self.opening()])
        institution = self.institution()
        unrelated = self.institution(name='Instituto Diferente', native='different-institution')
        self.admit()
        self.assertEqual(publisher_relationships(self.repo, unrelated['id'])['gazette']['state'], 'unknown')
        gazette = SourceRegistry(self.repo).get(self.source)
        gazette['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(gazette, gazette['revision'], 'gazette revoked')
        self.assertEqual(publisher_relationships(self.repo, institution['id'])['gazette']['state'], 'unknown')

    def test_gazette_relationships_have_bounded_continuation(self):
        from app.ingestion_inventory_relationships import publisher_relationships
        from unittest.mock import patch
        self.prepare([self.opening(native='A1', notice='01/2026'),
                      self.opening(native='A2', notice='02/2026')])
        institution = self.institution()
        self.admit()
        with patch('app.ingestion_inventory_relationships.LIMIT', 1):
            first = publisher_relationships(self.repo, institution['id'])['gazette']
            self.assertTrue(first['next_cursor'])
            second = publisher_relationships(self.repo, institution['id'], gazette_cursor=first['next_cursor'])['gazette']
        self.assertEqual([len(first['items']), len(second['items'])], [1, 1])
        self.assertNotEqual(first['items'][0]['record_key'], second['items'][0]['record_key'])
        self.assertIsNone(second['next_cursor'])
        with self.assertRaises(ValueError):
            publisher_relationships(self.repo, institution['id'], organizer_cursor=first['next_cursor'])

    def test_gazette_cursor_does_not_skip_a_second_revision(self):
        from app.ingestion_inventory_relationships import publisher_relationships
        from unittest.mock import patch
        self.prepare([self.opening()])
        institution = self.institution()
        self.admit()
        with self.repo.connection() as db:
            link = db.execute('SELECT source_id,record_key,revision,workspace_id FROM workspace_record_links LIMIT 1').fetchone()
            db.execute('''INSERT INTO discovery_record_versions(source_id,record_key,revision,payload,created_at)
                SELECT source_id,record_key,2,payload,created_at FROM discovery_record_versions
                WHERE source_id=? AND record_key=? AND revision=?''', (link['source_id'], link['record_key'], link['revision']))
            db.execute('INSERT INTO workspace_record_links VALUES (?,?,?,?)',
                       (link['source_id'], link['record_key'], 2, link['workspace_id']))
        with patch('app.ingestion_inventory_relationships.LIMIT', 1):
            first = publisher_relationships(self.repo, institution['id'])['gazette']
            self.assertTrue(first['next_cursor'])
            second = publisher_relationships(self.repo, institution['id'], gazette_cursor=first['next_cursor'])['gazette']
        self.assertEqual(first['state'], 'evidenced')
        self.assertEqual(second['state'], 'unknown')
        self.assertIsNone(second['next_cursor'])

    def test_authenticated_relationship_endpoint_is_scoped(self):
        from app import main
        from fastapi import HTTPException
        from platform_fixtures import configure_owner
        from starlette.requests import Request
        from unittest.mock import patch
        self.prepare([self.opening()])
        institution = self.institution()
        self.admit()
        owner = configure_owner(self.repo, self.entry['definition'])
        token = self.repo.login('fixture-owner', 'fixture-password')
        request = Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})
        with patch.object(main, 'REPO', self.repo):
            result = main.inventory_relationships(request, institution['id'])
            self.assertEqual(result['gazette']['state'], 'evidenced')
            with self.assertRaises(HTTPException) as invalid:
                main.inventory_relationships(request, institution['id'], organizer_cursor='bad-cursor')
            self.assertEqual(invalid.exception.status_code, 422)
            preferences = self.repo.get_region_preferences(owner)
            self.repo.set_region_preferences(owner, {**preferences,
                'states': [{'code': 'BB', 'name': 'Other', 'cities': []}]})
            with self.assertRaises(HTTPException) as error:
                main.inventory_relationships(request, institution['id'])
            self.assertEqual(error.exception.status_code, 404)


class InventoryOrganizerAssertions:
    prepare = OrganizerAssertions.prepare
    record = OrganizerAssertions.record
    candidate = OrganizerAssertions.candidate
    run_inspection_fetch = OrganizerAssertions.run_inspection_fetch
    inspected = OrganizerAssertions.inspected
    scan = OrganizerAssertions.scan
    retain = OrganizerAssertions.retain
    job = OrganizerAssertions.job
    institution_link = OrganizerAssertions.institution_link
    def test_organizer_relationships_continue_without_duplicates(self):
        from app.ingestion_inventory_relationships import publisher_relationships
        from unittest.mock import patch
        self.inspected('<a href="https://organizer.example.org/concursos/one">Página da banca organizadora</a>'
                       '<a href="https://organizer.example.org/concursos/two">Página da banca organizadora</a>')
        self.assertEqual(self.scan(), 'container_complete')
        with patch('app.ingestion_inventory_relationships.LIMIT', 1):
            first = publisher_relationships(self.repo, self.entry['id'])['organizer']
            self.assertTrue(first['next_cursor'])
            second = publisher_relationships(self.repo, self.entry['id'], organizer_cursor=first['next_cursor'])['organizer']
        self.assertEqual([len(first['items']), len(second['items'])], [1, 1])
        self.assertNotEqual(first['items'][0]['relationship_id'], second['items'][0]['relationship_id'])
        self.assertIsNone(second['next_cursor'])

    def test_organizer_relationship_requires_its_current_contest_link(self):
        from app.ingestion_inventory_relationships import publisher_relationships
        self.institution_link()
        roles = publisher_relationships(self.repo, self.parent_entry['id'])
        self.assertEqual(roles['organizer']['state'], 'evidenced')
        self.assertEqual(roles['organizer']['items'][0]['notice_id'], self.parent_workspace['notice_id'])
        self.assertEqual(len(roles['organizer']['items'][0]['sha256']), 64)
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete' WHERE source_id=?", (self.parent_source,))
        self.assertEqual(publisher_relationships(self.repo, self.parent_entry['id'])['organizer']['state'], 'unknown')


class InventoryGazetteSqliteTest(InventoryGazetteAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


class InventoryOrganizerSqliteTest(InventoryOrganizerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class InventoryGazettePostgresTest(InventoryGazetteAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class InventoryOrganizerPostgresTest(InventoryOrganizerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
