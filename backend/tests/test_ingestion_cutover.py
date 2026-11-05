import json
import os
import unittest

from app.ingestion_cutover import checkpoint_catalog, restore_catalog, resume_catalog
from app.ingestion_routes import RouteChanged, set_route
from app.job_queue import verify_lease
import test_ingestion_contracts as contracts


class CutoverAssertions:
    def prepare(self):
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated fixture'})
        with self.repo.connection() as db:
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?',
                       (json.dumps({'identity_evidence': {'source_id': 'source'}}), 'workspace'))
            for key in ('workspace', 'unaffected'):
                db.execute('INSERT INTO opportunities VALUES (?,?,?)', (key, json.dumps({'title': key}), 'confirmed'))
                db.execute('INSERT INTO catalog_records VALUES (?,1,?,0)', (key, json.dumps({'title': key})))
                db.execute('INSERT INTO catalog_dirty VALUES (?,1,0)', (key,))
            db.execute('UPDATE catalog_state SET revision=10,published_revision=10 WHERE id=1')

    def owners(self, mode):
        for key in ('shared-resources', 'source:source', 'catalog-publication'):
            with self.repo.connection() as db:
                epoch = db.execute('SELECT epoch FROM ingestion_routes WHERE id=?', (key,)).fetchone()[0]
            set_route(self.repo, key, mode, epoch, {'reason': 'isolated cutover ' + mode})

    def test_restore_preserves_other_cohorts_and_resume_rebuilds_applied_projections(self):
        self.prepare()
        owner = self.repo.create_user('fixture-reader', 'fixture-password')
        self.repo.add_document(owner, 'private-pdf', 'Private fixture', '/fixture/private.pdf')
        with self.repo.connection() as db:
            db.execute('INSERT INTO saved VALUES (?,?)', (owner, 'workspace'))
        self.version('already extracted')
        association = self.associate()
        with self.repo.connection() as db:
            db.execute("UPDATE contest_resources SET applied_generation=desired_generation,state='idle' WHERE id=?", (association,))
            db.execute("UPDATE worker_jobs SET state='succeeded' WHERE kind='ingestion_reconcile'")
            db.execute("UPDATE ingestion_projection_requests SET desired_generation=4,applied_generation=4 WHERE workspace_id='workspace'")
            before = dict(db.execute('SELECT * FROM contest_resources WHERE id=?', (association,)).fetchone())
        self.owners('paused')
        self.assertEqual(checkpoint_catalog(self.repo, 'cohort-one', ['workspace'])['captured'], 1)
        self.assertEqual(checkpoint_catalog(self.repo, 'cohort-one', ['workspace'])['captured'], 1)
        self.owners('v2')
        self.repo.set_profile(owner, 'Profile changed after the checkpoint')
        publisher = self.queue.enqueue('catalog_publish', 'stale-publication', {
            '_ingestion_fence': {'protocol': 'v2', 'routes': {'catalog-publication': 3}}})
        stale = self.queue.claim(['catalog_publish'])
        with self.repo.connection() as db:
            db.execute("UPDATE opportunities SET payload='{}' WHERE id='workspace'")
            db.execute("UPDATE catalog_records SET payload='{}',generation=9 WHERE opportunity_id='workspace'")
            db.execute("UPDATE catalog_dirty SET generation=9 WHERE opportunity_id='workspace'")
            db.execute('UPDATE catalog_state SET revision=20,published_revision=20 WHERE id=1')
        self.owners('paused')
        with self.assertRaisesRegex(ValueError, 'drain'):
            restore_catalog(self.repo, 'cohort-one')
        with self.repo.connection() as db:
            with self.assertRaises(RouteChanged):
                verify_lease(db, stale)
            db.execute("UPDATE worker_jobs SET state='cancelled',lease_until=NULL,lease_token=NULL WHERE id=?", (publisher,))
        restored = restore_catalog(self.repo, 'cohort-one')
        self.assertGreater(restored['revision'], 20)
        self.assertEqual(restore_catalog(self.repo, 'cohort-one'), restored)
        self.assertEqual(self.repo.get_profile(owner), 'Profile changed after the checkpoint')
        self.assertEqual(self.repo.saved(owner), ['workspace'])
        self.assertEqual(self.repo.document_path(owner, 'private-pdf'), '/fixture/private.pdf')
        self.assertIsNotNone(self.repo.login('fixture-reader', 'fixture-password'))
        with self.repo.connection() as db:
            for key in ('workspace', 'unaffected'):
                record = db.execute('SELECT payload,generation FROM catalog_records WHERE opportunity_id=?', (key,)).fetchone()
                self.assertEqual(json.loads(record['payload']), {'title': key})
                if key == 'workspace':
                    self.assertGreater(record['generation'], 9)
                else:
                    self.assertEqual(record['generation'], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 1)
            self.assertEqual(dict(db.execute('SELECT * FROM contest_resources WHERE id=?', (association,)).fetchone()), before)
        with self.assertRaises(RouteChanged):
            resume_catalog(self.repo, 'cohort-one')
        self.owners('v2')
        self.assertEqual(resume_catalog(self.repo, 'cohort-one')['projections_requested'], 1)
        self.assertEqual(resume_catalog(self.repo, 'cohort-one')['projections_requested'], 1)
        with self.repo.connection() as db:
            request = db.execute("SELECT * FROM ingestion_projection_requests WHERE workspace_id='workspace'").fetchone()
            self.assertEqual((request['desired_generation'], request['applied_generation']), (5, 4))
            self.assertEqual(dict(db.execute('SELECT * FROM contest_resources WHERE id=?', (association,)).fetchone()), before)

    def test_new_catalog_record_is_hidden_without_deleting_retained_identity(self):
        self.prepare()
        with self.repo.connection() as db:
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES ('new','edition:new',?,0)",
                       (json.dumps({'identity_evidence': {'source_id': 'source'}}),))
        self.owners('paused')
        checkpoint_catalog(self.repo, 'new-cohort', ['new'])
        with self.repo.connection() as db:
            db.execute("INSERT INTO opportunities VALUES ('new','{}','confirmed')")
            db.execute("INSERT INTO catalog_records VALUES ('new',1,'{}',0)")
        restore_catalog(self.repo, 'new-cohort')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT category FROM opportunities WHERE id='new'").fetchone()[0], 'review')
            self.assertIsNone(db.execute("SELECT payload FROM catalog_records WHERE opportunity_id='new'").fetchone()[0])
            self.assertIsNotNone(db.execute("SELECT id FROM contest_workspaces WHERE id='new'").fetchone())

    def test_checkpoint_requires_paused_owners_and_exact_identity_manifest(self):
        self.prepare()
        with self.assertRaises(RouteChanged):
            checkpoint_catalog(self.repo, 'cohort', ['workspace'])
        self.owners('paused')
        checkpoint_catalog(self.repo, 'cohort', ['workspace'])
        with self.assertRaises(ValueError):
            checkpoint_catalog(self.repo, 'cohort', ['workspace', 'workspace'])
        with self.repo.connection() as db:
            db.execute("UPDATE contest_workspaces SET payload=? WHERE id='workspace'",
                       (json.dumps({'identity_evidence': {'source_id': 'other-source'}}),))
        with self.assertRaisesRegex(RouteChanged, 'publisher'):
            restore_catalog(self.repo, 'cohort')


class CutoverSqliteTest(CutoverAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    version = contracts.IngestionContractsTest.version
    associate = contracts.IngestionContractsTest.associate


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class CutoverPostgresTest(CutoverAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
    version = contracts.IngestionContractsTest.version
    associate = contracts.IngestionContractsTest.associate
