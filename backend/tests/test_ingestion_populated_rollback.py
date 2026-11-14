"""Synthetic populated current-schema rehearsal; not a restored production baseline."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import hashlib
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from app.catalog_projection import dispatch_catalog
from app.ingestion_facts import extract_page_facts
from app.ingestion_migrate import main
from app.ingestion_routes import RouteChanged, set_route
from app.job_queue import verify_lease
from app.snapshot import read_snapshot
from app.worker import process_job
from collectors.archive import read_public_archive
from collectors.sources import archive_response
from test_ingestion_gazette import edition_pdf
from test_ingestion_projection import ProjectionAssertions
import test_ingestion_contracts as contracts


class PopulatedRollbackAssertions:
    setUp = contracts.IngestionContractsTest.setUp
    prepare = ProjectionAssertions.prepare
    record = ProjectionAssertions.record
    retain = ProjectionAssertions.retain
    job = ProjectionAssertions.job
    workspace = ProjectionAssertions.workspace
    pending = ProjectionAssertions.pending
    extracted = ProjectionAssertions.extracted
    project = ProjectionAssertions.project

    def cli(self, *arguments):
        environment = {'DENTRO_DATA_DIR': str(self.directory),
                       'DATABASE_URL': getattr(self.repo, 'database_url', '')}
        output = io.StringIO()
        with patch.dict(os.environ, environment), patch('sys.argv', ['ingestion_migrate', *arguments]), redirect_stdout(output):
            main()
        return json.loads(output.getvalue())

    def owners(self, mode):
        for domain in ('shared-resources', 'source:' + self.source, 'catalog-publication'):
            with self.repo.connection() as db:
                epoch = db.execute('SELECT epoch FROM ingestion_routes WHERE id=?', (domain,)).fetchone()[0]
            set_route(self.repo, domain, mode, epoch, {'reason': 'synthetic populated rollback'})

    def legacy_population(self):
        body = edition_pdf([['Legacy concurso publicacao; employer and edition ownership unconfirmed.']])
        digest = hashlib.sha256(body).hexdigest()
        document = {'url': 'https://publisher.example.org/old.pdf', 'sha256': digest,
                    'archive_key': archive_response('legacy', body, digest), 'media_type': 'application/pdf'}
        self.legacy_document = document
        with self.repo.connection() as db:
            for number in range(6):
                metadata = json.dumps(document) if number < 4 else None if number == 4 else 'invalid-json'
                db.execute('INSERT INTO linked_resources(resource_key,source_id,url,document) VALUES (?,?,?,?)',
                           ('legacy-' + str(number), self.source, document['url'] + '?edition=' + str(number), metadata))
        # These pre-fence rows model old persisted jobs; current enqueue correctly rejects legacy work under v2.
        with self.repo.connection() as db:
            for kind, key in (('document_link_attach', 'legacy-attachment'), ('catalog_publish', 'legacy-publisher')):
                db.execute("""INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at)
                    VALUES (?,?,?,'{}','queued',0,5,0,0)""", (key, key, kind))

    def storage_counts(self):
        with self.repo.connection() as db:
            return {table: db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                    for table in ('resource_versions', 'document_page_versions', 'processing_turns', 'ingestion_page_facts')}

    def test_cli_migration_then_fenced_cohort_restore_and_retained_fact_resume(self):
        self.extracted()
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_complete')
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'synthetic populated catalog'})
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_INCREMENTAL_CATALOG': '1'}):
            path = str(Path(folder) / 'catalog.json')
            item = self.project()
            owner = self.repo.create_user('rollback-owner', 'fixture-password')
            private_path = self.directory / 'private-material.pdf'
            private_path.write_bytes(edition_pdf([['Private material must never enter public catalog.']]))
            self.repo.add_document(owner, 'private-material', 'Private material', str(private_path))
            with self.repo.connection() as db:
                db.execute('INSERT INTO saved VALUES (?,?)', (owner, item['id']))
                opportunity = json.loads(db.execute('SELECT payload FROM opportunities WHERE id=?', (item['id'],)).fetchone()[0])
                catalog = json.loads(db.execute('SELECT payload FROM catalog_records WHERE opportunity_id=?', (item['id'],)).fetchone()[0])
                opportunity.update(id='unaffected', title='Unaffected')
                catalog.update(id='unaffected', title='Unaffected')
                db.execute("INSERT INTO opportunities VALUES ('unaffected',?, 'confirmed')", (json.dumps(opportunity),))
                db.execute("INSERT INTO catalog_records VALUES ('unaffected',1,?,0)", (json.dumps(catalog),))
            self.legacy_population()
            before = self.storage_counts()
            preview = self.cli('preview')
            self.assertEqual(preview['writes'], 0)
            self.assertEqual(preview['counts']['linked_resources'], 8)
            self.assertEqual(self.storage_counts(), before)
            self.owners('paused')
            for _ in range(5):
                migrated = self.cli('apply', '--migration-id', 'synthetic-populated', '--batch-size', '2')
            self.assertTrue(migrated['complete'])
            self.assertEqual(migrated['counts']['version_retained_ownership_unresolved'], 4)
            self.assertEqual(migrated['counts']['invalid_metadata'], 1)
            self.assertEqual(self.cli('apply', '--migration-id', 'synthetic-populated')['counts'], migrated['counts'])
            retired = self.cli('retire-jobs', '--migration-id', 'synthetic-populated', '--reason', 'bounded rehearsal')
            self.assertTrue(retired['complete'])
            self.assertEqual(sum(retired['counts'].values()), 2)
            self.assertEqual(self.cli('catalog-checkpoint', '--checkpoint-id', 'populated', '--workspace-id', item['id'])['captured'], 1)
            stable = self.storage_counts()
            with self.repo.connection() as db:
                generations = [(row[0], row[1]) for row in db.execute('SELECT desired_generation,applied_generation FROM contest_resources ORDER BY id').fetchall()]
            self.assertTrue(generations)
            self.assertTrue(all(desired == applied for desired, applied in generations))
            self.owners('v2')
            self.repo.set_profile(owner, 'Changed after checkpoint; retain this private profile.')
            with self.repo.connection() as db:
                db.execute("UPDATE catalog_records SET payload='{}',generation=generation+1 WHERE opportunity_id=?", (item['id'],))
                db.execute('UPDATE catalog_state SET revision=revision+10 WHERE id=1')
                previous = db.execute('SELECT revision FROM catalog_state WHERE id=1').fetchone()[0]
            dispatch_catalog(self.repo, path, int(time.time()) + 60)
            publisher = self.queue.claim(['catalog_publish'])
            self.assertIsNotNone(publisher)
            # A real pending projection retains its complete desired/applied facts; rollback must fence its old epoch.
            with self.repo.connection() as db:
                db.execute('UPDATE ingestion_projection_requests SET desired_generation=desired_generation+1 WHERE workspace_id=?', (item['id'],))
            from app.ingestion_projection import dispatch_workspace_projections
            self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
            pending = self.queue.claim(['ingestion_project'])
            self.assertIsNotNone(pending)
            self.owners('paused')
            with self.assertRaisesRegex(ValueError, 'drain'):
                self.cli('catalog-restore', '--checkpoint-id', 'populated')
            for job in (publisher, pending):
                with self.repo.connection() as db, self.assertRaises(RouteChanged):
                    verify_lease(db, job)
                self.assertEqual(process_job(self.repo, self.queue, job, path), 'superseded')
            restored = self.cli('catalog-restore', '--checkpoint-id', 'populated')
            self.assertGreater(restored['revision'], previous)
            self.assertEqual(self.cli('catalog-restore', '--checkpoint-id', 'populated'), restored)
            with self.repo.connection() as db:
                epoch = db.execute("SELECT epoch FROM ingestion_routes WHERE id='catalog-publication'").fetchone()[0]
            set_route(self.repo, 'catalog-publication', 'v2', epoch, {'reason': 'publish restored cohort only'})
            dispatch_catalog(self.repo, path, int(time.time()) + 120)
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['catalog_publish']), path), 'succeeded')
            self.assertIn(item['id'], {row['id'] for row in read_snapshot(path)['items']})
            self.owners('v2')
            self.assertEqual(self.cli('catalog-resume', '--checkpoint-id', 'populated')['projections_requested'], 1)
            self.assertEqual(self.project()['catalog_decision']['inclusion'], 'active')
            self.assertEqual(self.storage_counts(), stable)
            self.assertEqual(self.repo.saved(owner), [item['id']])
            self.assertEqual(self.repo.document_path(owner, 'private-material'), str(private_path))
            self.assertTrue(self.repo.get_profile(owner).startswith('Changed after checkpoint'))
            with self.repo.connection() as db:
                self.assertEqual(json.loads(db.execute("SELECT payload FROM catalog_records WHERE opportunity_id='unaffected'").fetchone()[0]), catalog)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_key IN ('legacy-attachment','legacy-publisher') AND state='cancelled'").fetchone()[0], 2)
                self.assertEqual([(row[0], row[1]) for row in db.execute('SELECT desired_generation,applied_generation FROM contest_resources ORDER BY id').fetchall()], generations)
                self.assertEqual(db.execute('SELECT MAX(version) FROM ingestion_schema_versions').fetchone()[0], 39)
            _, retained = read_public_archive(self.legacy_document['archive_key'], self.legacy_document['sha256'], 1024 * 1024)
            self.assertEqual(hashlib.sha256(retained).hexdigest(), self.legacy_document['sha256'])
            self.assertNotIn('Private material', Path(path).read_text())
            self.assertTrue(private_path.exists())
            self.assertIsNone(self.queue.claim(['ingestion_reconcile']))


class PopulatedRollbackSqliteTest(PopulatedRollbackAssertions, unittest.TestCase):
    def repository(self, path):
        self.directory = Path(path).parent
        return LocalRepository(str(self.directory / 'development.sqlite3'))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PopulatedRollbackPostgresTest(PopulatedRollbackAssertions, unittest.TestCase):
    def repository(self, path):
        self.directory = Path(path).parent
        return contracts.IngestionPostgresTest.repository(self, path)
