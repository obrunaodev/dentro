from postgres_fixtures import PostgreSQLFixture as LocalRepository
import hashlib
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path

from app.ingestion_migrate import MAX_LEGACY_METADATA_BYTES, ReadOnlyRepository, apply_batch, preview, repair_invalid_metadata
from app.ingestion_routes import RouteChanged, set_route
from app.ingestion_retirement import retire_jobs
from app.job_queue import JobQueue


class IngestionMigrationTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'fixture.sqlite'
        self.repo = self.repository()
        digest = hashlib.sha256(b'fixture').hexdigest()
        self.document = {'url': 'https://publisher.example.org/notice.pdf', 'sha256': digest,
                         'archive_key': 'source/' + digest, 'media_type': 'application/pdf'}
        with self.repo.connection() as db:
            for number in range(3):
                db.execute('INSERT INTO linked_resources(resource_key,source_id,url,document) VALUES (?,?,?,?)',
                    (f'resource-{number}', 'source', self.document['url'] + '?id=' + str(number),
                     json.dumps(self.document) if number != 1 else None))

    def repository(self):
        return LocalRepository(str(self.path))

    def test_preview_does_not_initialize_or_modify_schema(self):
        if hasattr(self.repo, 'database_url'):
            reader = ReadOnlyRepository(self.repo.database_url, self.path)
        else:
            reader = ReadOnlyRepository(None, self.path)
        result = preview(reader)
        self.assertEqual(result['writes'], 0)
        self.assertEqual(result['counts']['linked_resources'], 3)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_migrations').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_state').fetchone()[0], 0)
        with reader.connection() as db, self.assertRaises(Exception):
            db.execute("INSERT INTO ingestion_organizations VALUES ('forbidden','{}')")

    def test_apply_requires_paused_owner_and_drained_leases(self):
        with self.assertRaises(RouteChanged):
            apply_batch(self.repo, 'fixture')
        set_route(self.repo, 'shared-resources', 'legacy', 0, {'reason': 'compatibility installed'})
        queue = JobQueue(self.repo)
        queue.enqueue('document_links', 'legacy', {})
        job = queue.claim(['document_links'])
        set_route(self.repo, 'shared-resources', 'paused', 1, {'reason': 'pause'})
        with self.assertRaisesRegex(ValueError, 'drain'):
            apply_batch(self.repo, 'fixture')
        queue.cancel_superseded(job, 'maintenance drain')
        self.assertTrue(apply_batch(self.repo, 'fixture')['complete'])

    def test_backfill_is_resumable_idempotent_and_does_not_invent_ownership(self):
        set_route(self.repo, 'shared-resources', 'paused', 0, {'reason': 'fixture drained'})
        first = apply_batch(self.repo, 'fixture', batch_size=1)
        self.assertFalse(first['complete'])
        for _ in range(3):
            result = apply_batch(self.repo, 'fixture', batch_size=1)
        self.assertTrue(result['complete'])
        self.assertEqual(result['counts'], {'version_retained_ownership_unresolved': 2, 'awaiting_download': 1})
        self.assertEqual(apply_batch(self.repo, 'fixture')['counts'], result['counts'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM linked_resources').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], 0)

    def test_invalid_metadata_is_retained_as_unresolved(self):
        set_route(self.repo, 'shared-resources', 'paused', 0, {'reason': 'fixture'})
        with self.repo.connection() as db:
            db.execute("UPDATE linked_resources SET document='not-json' WHERE resource_key='resource-0'")
        result = apply_batch(self.repo, 'fixture')
        self.assertEqual(result['counts']['invalid_metadata'], 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT document FROM linked_resources WHERE resource_key='resource-0'").fetchone()[0], 'not-json')

    def test_large_extracted_text_is_preserved_without_copying_it_into_raw_versions(self):
        set_route(self.repo, 'shared-resources', 'paused', 0, {'reason': 'fixture'})
        legacy = json.dumps({**self.document, 'pages': [{'page': 1, 'text': 'x' * 1048576}]})
        with self.repo.connection() as db:
            db.execute("UPDATE linked_resources SET document=? WHERE resource_key='resource-0'", (legacy,))
        result = apply_batch(self.repo, 'fixture')
        self.assertEqual(result['counts'], {'version_retained_ownership_unresolved': 2, 'awaiting_download': 1})
        with self.repo.connection() as db:
            version = json.loads(db.execute("SELECT payload FROM resource_versions WHERE resource_key='resource-0'").fetchone()[0])
            self.assertEqual(version, self.document)
            self.assertEqual(db.execute("SELECT document FROM linked_resources WHERE resource_key='resource-0'").fetchone()[0], legacy)
            receipt = json.loads(db.execute("SELECT payload FROM ingestion_migration_items WHERE item_key='resource-0'").fetchone()[0])
            self.assertEqual(receipt['legacy_document_sha256'], hashlib.sha256(legacy.encode()).hexdigest())
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], 0)

    def test_metadata_repair_keeps_the_original_failure_receipt_and_resumes_idempotently(self):
        set_route(self.repo, 'shared-resources', 'paused', 0, {'reason': 'fixture'})
        with self.repo.connection() as db:
            db.execute("UPDATE linked_resources SET document='not-json' WHERE resource_key='resource-0'")
        apply_batch(self.repo, 'fixture')
        legacy = json.dumps({**self.document, 'pages': [{'page': 1, 'text': 'x' * 1048576}]})
        with self.repo.connection() as db:
            db.execute("UPDATE linked_resources SET document=? WHERE resource_key='resource-0'", (legacy,))
        result = repair_invalid_metadata(self.repo, 'fixture', 1)
        self.assertFalse(result['complete'])
        self.assertEqual(result['counts'], {'version_retained_ownership_unresolved': 1})
        self.assertTrue(repair_invalid_metadata(self.repo, 'fixture', 1)['complete'])
        self.assertEqual(repair_invalid_metadata(self.repo, 'fixture', 1)['counts'], result['counts'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT outcome FROM ingestion_migration_items WHERE migration_id='fixture' AND item_key='resource-0'").fetchone()[0], 'invalid_metadata')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 0)
        set_route(self.repo, 'shared-resources', 'v2', 1, {'reason': 'resume'})
        with self.assertRaises(RouteChanged):
            repair_invalid_metadata(self.repo, 'fixture')

    def test_oversized_legacy_metadata_is_not_loaded_or_misreported_as_a_missing_download(self):
        set_route(self.repo, 'shared-resources', 'paused', 0, {'reason': 'fixture'})
        legacy = 'x' * (MAX_LEGACY_METADATA_BYTES + 1)
        with self.repo.connection() as db:
            db.execute("UPDATE linked_resources SET document=? WHERE resource_key='resource-0'", (legacy,))
        result = apply_batch(self.repo, 'fixture')
        self.assertEqual(result['counts']['metadata_read_limit_exceeded'], 1)
        self.assertEqual(result['counts']['awaiting_download'], 1)
        with self.repo.connection() as db:
            receipt = json.loads(db.execute("SELECT payload FROM ingestion_migration_items WHERE item_key='resource-0'").fetchone()[0])
            self.assertEqual(receipt['metadata_bytes'], len(legacy))
            self.assertIsNone(receipt['legacy_document_sha256'])

    def test_retirement_preserves_exact_rows_and_resumes_without_replaying_work(self):
        queue = JobQueue(self.repo)
        keys = [queue.enqueue(kind, kind, {'url': 'https://publisher.example.org/file.pdf', 'owner_id': 7})
                for kind in ('document_links', 'semantic_index', 'history', 'catalog_publish')]
        queue.enqueue('source_validation', 'unrelated', {'source_id': 'source'})
        with self.repo.connection() as db:
            before = {row['id']: dict(row) for row in db.execute('SELECT * FROM worker_jobs').fetchall()}
        for domain in ('shared-resources', 'catalog-publication'):
            set_route(self.repo, domain, 'paused', 0, {'reason': 'isolated retirement'})
        first = retire_jobs(self.repo, 'fixture', 'Superseded by proven v2 work', 1)
        self.assertFalse(first['complete'])
        result = first
        for _ in range(4):
            result = retire_jobs(self.repo, 'fixture', 'Superseded by proven v2 work', 1)
        self.assertTrue(result['complete'])
        self.assertEqual(sum(result['counts'].values()), 4)
        self.assertEqual(retire_jobs(self.repo, 'fixture', 'Superseded by proven v2 work')['counts'], result['counts'])
        with self.repo.connection() as db:
            manifest = db.execute('SELECT * FROM ingestion_retired_jobs ORDER BY job_id').fetchall()
            self.assertEqual({row['job_id'] for row in manifest}, set(keys))
            for row in manifest:
                self.assertEqual(json.loads(row['previous_row']), before[row['job_id']])
                self.assertEqual(row['reason'], 'Superseded by proven v2 work')
            untouched = db.execute("SELECT * FROM worker_jobs WHERE job_key='unrelated'").fetchone()
            self.assertEqual(dict(untouched), before[untouched['id']])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state='cancelled'").fetchone()[0], 4)

    def test_retirement_requires_both_paused_domains_and_all_legacy_leases_drained(self):
        queue = JobQueue(self.repo)
        queue.enqueue('semantic_index', 'running-index', {})
        job = queue.claim(['semantic_index'])
        set_route(self.repo, 'shared-resources', 'paused', 0, {'reason': 'pause processing'})
        with self.assertRaises(RouteChanged):
            retire_jobs(self.repo, 'fixture', 'maintenance')
        set_route(self.repo, 'catalog-publication', 'paused', 0, {'reason': 'pause publication'})
        with self.assertRaisesRegex(ValueError, 'drain'):
            retire_jobs(self.repo, 'fixture', 'maintenance')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_migrations').fetchone()[0], 0)
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        self.assertTrue(retire_jobs(self.repo, 'fixture', 'maintenance')['complete'])
        with self.repo.connection() as db:
            journal = json.loads(db.execute('SELECT previous_row FROM ingestion_retired_jobs').fetchone()[0])
            self.assertEqual(journal['state'], 'running')
            self.assertEqual(journal['lease_token'], job['lease_token'])

    def test_retirement_keeps_v2_compatibility_jobs_and_reports_preview_without_writes(self):
        for domain in ('shared-resources', 'catalog-publication'):
            set_route(self.repo, domain, 'v2', 0, {'reason': 'v2 fixture'})
        queue = JobQueue(self.repo)
        queue.enqueue('catalog_publish', 'v2-publish', {'_ingestion_fence': {
            'protocol': 'v2', 'routes': {'catalog-publication': 1}}})
        queue.enqueue('ingestion_project', 'v2-project', {'_ingestion_fence': {
            'protocol': 'v2', 'routes': {'shared-resources': 1}}})
        for domain in ('shared-resources', 'catalog-publication'):
            set_route(self.repo, domain, 'paused', 1, {'reason': 'pause'})
        reader = ReadOnlyRepository(getattr(self.repo, 'database_url', None), self.path)
        self.assertEqual(preview(reader)['legacy_jobs_by_kind_state'], [])
        self.assertEqual(retire_jobs(self.repo, 'fixture', 'maintenance')['counts'], {})
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state='queued'").fetchone()[0], 2)

    def test_retirement_plan_cannot_resume_under_a_new_epoch_or_reason(self):
        for domain in ('shared-resources', 'catalog-publication'):
            set_route(self.repo, domain, 'paused', 0, {'reason': 'pause'})
        self.assertTrue(retire_jobs(self.repo, 'fixture', 'maintenance')['complete'])
        with self.assertRaisesRegex(RouteChanged, 'plan'):
            retire_jobs(self.repo, 'fixture', 'different maintenance')
        set_route(self.repo, 'shared-resources', 'paused', 1, {'reason': 'replace owner'})
        with self.assertRaisesRegex(RouteChanged, 'plan'):
            retire_jobs(self.repo, 'fixture', 'maintenance')

    def test_interrupted_manifest_transaction_does_not_cancel_a_partial_batch(self):
        queue = JobQueue(self.repo)
        keys = sorted(queue.enqueue('document_links', 'link-' + str(number), {}) for number in range(2))
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET payload=? WHERE id=?', (json.dumps({'legacy': 'x' * 1048576}), keys[1]))
        for domain in ('shared-resources', 'catalog-publication'):
            set_route(self.repo, domain, 'paused', 0, {'reason': 'pause'})
        with self.assertRaisesRegex(ValueError, '1 MiB'):
            retire_jobs(self.repo, 'fixture', 'maintenance')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_retired_jobs').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_migrations').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state='queued'").fetchone()[0], 2)
            db.execute("UPDATE worker_jobs SET payload='{}' WHERE id=?", (keys[1],))
        self.assertEqual(sum(retire_jobs(self.repo, 'fixture', 'maintenance')['counts'].values()), 2)

    def test_cancellation_failure_rolls_back_the_entire_inserted_manifest(self):
        queue = JobQueue(self.repo)
        for number in range(3):
            queue.enqueue('document_links', 'link-' + str(number), {'record': number})
        for domain in ('shared-resources', 'catalog-publication'):
            set_route(self.repo, domain, 'paused', 0, {'reason': 'pause'})
        with self.repo.connection() as db:
            if hasattr(db, 'raw'):
                db.execute('''CREATE FUNCTION reject_retirement_fixture() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN IF NEW.state='cancelled' THEN RAISE EXCEPTION 'Fixture cancellation failure'; END IF;
                    RETURN NEW; END $$''')
                db.execute('''CREATE TRIGGER reject_retirement_fixture BEFORE UPDATE ON worker_jobs
                    FOR EACH ROW EXECUTE FUNCTION reject_retirement_fixture()''')
            else:
                db.execute('''CREATE TRIGGER reject_retirement_fixture BEFORE UPDATE ON worker_jobs
                    WHEN NEW.state='cancelled' BEGIN SELECT RAISE(ABORT,'Fixture cancellation failure'); END''')
        with self.assertRaisesRegex(Exception, 'Fixture cancellation failure'):
            retire_jobs(self.repo, 'fixture', 'maintenance')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_retired_jobs').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_migrations').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state='queued'").fetchone()[0], 3)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionMigrationPostgresTest(IngestionMigrationTest):
    def repository(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        schema = 'ingestion_migration_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        return PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
