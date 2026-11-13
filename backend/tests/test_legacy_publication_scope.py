"""A shared PDF does not transfer one concurso's permission to another."""
import copy
import json
import os
import unittest

import test_ingestion_contracts as contracts
import test_legacy_publication_commit as publication
from app.ingestion_admission import admit_record
from app.legacy_publication_validation import observation_current


class SharedDocumentPermissionTest(unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    prepare = publication.PublicationCommitTest.prepare
    record = publication.PublicationCommitTest.record
    retain = publication.PublicationCommitTest.retain
    job = publication.PublicationCommitTest.job
    workspace = publication.PublicationCommitTest.workspace
    prepare_case = publication.PublicationCommitTest.prepare_case
    publish = publication.PublicationCommitTest.publish

    def pending(self, two=False):
        self.prepare()
        url = 'https://cdn.example.net/783910.pdf'
        records = self.retain(self.record(document_url=url),
            self.record('other', notice='02/2026', document_url=url),
            self.record('independent', notice='01/2026', document_url=url))
        for record in records:
            admit_record(self.repo, self.job(record))
        return records, self.queue.claim(['ingestion_fetch'])

    def prepare_shared(self):
        self.prepare_case()
        with self.repo.connection() as db:
            workspaces = [dict(row) for row in db.execute('SELECT id,payload FROM contest_workspaces')]
            self.subject = next(row['id'] for row in workspaces if json.loads(row['payload']).get('notice_id') == '1/2026')
            self.other = next(row['id'] for row in workspaces if json.loads(row['payload']).get('notice_id') == '2/2026')
            self.assertNotEqual(self.subject, self.other)
            self.assertEqual(db.execute('SELECT COUNT(DISTINCT workspace_id) FROM ingestion_resource_grants').fetchone()[0], 2)
        self.publish()
        self.assertEqual(len(self.repo.public_records()), 1)

    def test_revoked_concurso_cannot_borrow_other_concurso_grant(self):
        self.prepare_shared()
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE workspace_id=?', (self.subject,))
            self.assertGreater(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants WHERE workspace_id=? AND active=1', (self.other,)).fetchone()[0], 0)
        self.assertEqual(self.repo.public_records(), [])
        # Refuse a new write too, rather than merely hiding the stale row on reads.
        with self.repo.connection() as db:
            identity = {'institution': 'Instituto de Pesquisa', 'notice_id': '01/2026'}
            self.assertFalse(observation_current(db, self.source, self.observation, identity))

    def test_revoked_subject_cannot_create_a_new_catalog_record(self):
        self.prepare_case()
        with self.repo.connection() as db:
            rows=db.execute('SELECT id,payload FROM contest_workspaces').fetchall()
            subject=next(row['id'] for row in rows if json.loads(row['payload']).get('notice_id')=='1/2026')
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE workspace_id=?',(subject,))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunities').fetchone()[0],0)
        self.publish()
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunities').fetchone()[0],0)
        self.assertEqual(self.repo.public_records(),[])

    def test_revoking_unrelated_concurso_preserves_the_current_subject(self):
        self.prepare_shared()
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE workspace_id=?', (self.other,))
        self.assertEqual(len(self.repo.public_records()), 1)

    def test_independent_grant_for_same_concurso_remains_valid(self):
        self.prepare_shared()
        with self.repo.connection() as db:
            grants = db.execute('SELECT id FROM ingestion_resource_grants WHERE workspace_id=? ORDER BY id', (self.subject,)).fetchall()
            self.assertEqual(len(grants), 2)
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE id=?', (grants[0]['id'],))
        self.assertEqual(len(self.repo.public_records()), 1)

    def test_identity_and_unit_must_match_the_grant(self):
        self.prepare_shared()
        with self.repo.connection() as db:
            expected = {'institution': 'Instituto de Pesquisa', 'notice_id': '1/2026'}
            self.assertTrue(observation_current(db, self.source, self.observation, expected))
            for identity in (None, {**expected, 'institution': 'Different Institution'}, {**expected, 'notice_id': 'unknown'}):
                self.assertFalse(observation_current(db, self.source, self.observation, identity))
            for changes in ({'unit_key': 'unrelated-unit'}, {'act_isolated': True}):
                observation = copy.deepcopy(self.observation)
                observation['documents'][0].update(changes)
                self.assertFalse(observation_current(db, self.source, observation, expected))

    def test_ambiguous_issuer_identity_does_not_select_another_grant(self):
        self.prepare_shared()
        with self.repo.connection() as db:
            other=json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?',(self.other,)).fetchone()[0])
            other.update(institution_id='separate-canonical-issuer',notice_id='1/2026')
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?',(json.dumps(other),self.other))
        self.assertEqual(self.repo.public_records(),[])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class SharedDocumentPermissionPostgresTest(SharedDocumentPermissionTest):
    repository = contracts.IngestionPostgresTest.repository


class IsolatedUnitPermissionTest(unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository

    def test_explicit_unit_cannot_widen_into_neighboring_act(self):
        import test_ingestion_units as units
        from test_ingestion_validated_pages import select_pages
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_units import isolated_act_pages
        from app.page_validation_store import resolve_page
        from app.page_validation_readers import resolved_page
        from test_ingestion_employers import EmployerAssertions
        units.UnitAssertions.prepare(self, [units.UnitAssertions.act(self, 'A1', 'Instituto Um')
            + units.UnitAssertions.act(self, 'A2', 'Instituto Um')])
        EmployerAssertions.institution(self)
        units.UnitAssertions.run_turn(self)
        digest, policy, _ = select_pages(self.repo, [(1, 'native')])
        units.UnitAssertions.admit_all(self)
        for _ in range(4):
            job = self.queue.claim(['ingestion_reconcile'])
            if job is None:
                break
            reconcile_pdf(self.repo, job)
        with self.repo.connection() as db:
            rows = [dict(r) for r in db.execute('''SELECT c.*,w.payload AS workspace FROM contest_resources c
                JOIN contest_workspaces w ON w.id=c.workspace_id ORDER BY c.unit_key''')]
            self.assertEqual(len(rows), 2)
            row = rows[0]
            workspace = json.loads(row['workspace'])
            self.assertEqual(workspace['identity_state'], 'confirmed')
            self.assertIsNotNone(workspace['institution_id'])
            document = json.loads(db.execute('SELECT payload FROM resource_versions WHERE digest=? LIMIT 1', (digest,)).fetchone()[0])
            own = isolated_act_pages(db, row['id'], row['desired_generation'], digest)
            other = isolated_act_pages(db, rows[1]['id'], rows[1]['desired_generation'], digest)
            doc = {**document, 'unit_key': row['unit_key'], 'act_isolated': True, 'kind': 'gazette_act', 'pages': own}
            identity = {'institution': workspace['institution'], 'notice_id': workspace['notice_id']}
            self.assertTrue(observation_current(db, self.source, {'documents': [doc]}, identity))
            self.assertFalse(observation_current(db, self.source, {'documents': [{**doc, 'pages': other}]}, identity))
            full = resolved_page(resolve_page(db, digest, 1, policy))
            self.assertFalse(observation_current(db, self.source, {'documents': [{**doc, 'pages': [full]}]}, identity))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IsolatedUnitPermissionPostgresTest(IsolatedUnitPermissionTest):
    repository = contracts.IngestionPostgresTest.repository
