from postgres_fixtures import PostgreSQLFixture as LocalRepository
import os
from pathlib import Path
import tempfile
import unittest

from app.job_queue import JobQueue, LeaseLost
from app.linked_resources import register_link, normalized_resource_url, store_linked_resource, attachment_resource


class LinkedResourceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.repo = LocalRepository(str(Path(folder.name) / 'test.sqlite'))
        self.queue = JobQueue(self.repo)
        self.url = 'https://publisher.example.org/edital.pdf?id=1&v=2'
        self.origin = {'id': 1, 'url': 'https://publisher.example.org/concurso/1'}
        self.parent = self.origin['url'] + '/autorizacao.pdf'
        self.document = {'url': self.url, 'archive_key': 'source/' + 'a' * 64, 'sha256': 'a' * 64}
        self._origins()

    def _origins(self):
        with self.repo.connection() as db:
            db.execute("INSERT INTO source_runs(id,source_id,status,checked_at,result) VALUES (1,'source','success','2026-11-02','{}')")
            db.execute("INSERT INTO source_runs(id,source_id,status,checked_at,result) VALUES (2,'other-source','success','2026-11-02','{}')")
            for number in range(1, 5):
                db.execute('INSERT INTO source_observations(rowid,run_id,payload) VALUES (?,?,?)',
                           (number, 2 if number == 4 else 1, '{}'))

    def test_normalization_preserves_query_semantics_and_path_case(self):
        self.assertEqual(normalized_resource_url('https://PUBLISHER.example.org:443/a%2fb.PDF?x=2&x=1#p=3'),
                         'https://publisher.example.org/a%2Fb.PDF?x=2&x=1')
        self.assertEqual(normalized_resource_url('https://publisher.example.org'), 'https://publisher.example.org/')
        self.assertNotEqual(normalized_resource_url(self.url), normalized_resource_url(self.url.replace('id=1&v=2', 'v=2&id=1')))
        with self.assertRaises(ValueError):
            normalized_resource_url('https://publisher.example.org@untrusted.test:81/')

    def test_one_fetch_preserves_distinct_publication_origins(self):
        self.assertEqual(register_link(self.repo, 'source', self.origin, self.parent, self.url), 1)
        self.assertEqual(register_link(self.repo, 'source', {**self.origin, 'id': 2}, self.parent, self.url + '#p=2'), 0)
        second = {'id': 3, 'url': 'https://publisher.example.org/concurso/2'}
        self.assertEqual(register_link(self.repo, 'source', second, self.parent, self.url), 0)
        job = self.queue.claim(['document_links'])
        store_linked_resource(self.repo, job, self.document)
        self.queue.finish(job)
        self.assertIsNone(self.queue.claim(['document_links']))
        seen = []
        for _ in range(2):
            attach = self.queue.claim(['document_link_attach'])
            payload, document = attachment_resource(self.repo, attach)
            seen.append(payload['observation_id'])
            self.assertEqual(document['archive_key'], self.document['archive_key'])
            self.queue.finish(attach)
        self.assertEqual(sorted(seen), [1, 3])
        self.assertIsNone(self.queue.claim(['document_link_attach']))

    def test_origin_arriving_after_fetch_gets_cached_content_without_download(self):
        register_link(self.repo, 'source', self.origin, self.parent, self.url)
        fetch = self.queue.claim(['document_links'])
        store_linked_resource(self.repo, fetch, self.document)
        self.queue.finish(fetch)
        register_link(self.repo, 'source', {'id': 2, 'url': self.origin['url'] + '-new'}, self.parent, self.url)
        self.assertIsNone(self.queue.claim(['document_links']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) n FROM worker_jobs WHERE kind='document_link_attach'").fetchone()['n'], 2)

    def test_existing_fetch_does_not_reset_a_live_lease(self):
        register_link(self.repo, 'source', self.origin, self.parent, self.url)
        job = self.queue.claim(['document_links'])
        register_link(self.repo, 'source', {**self.origin, 'id': 2}, self.parent + '-other', self.url)
        self.assertEqual(self.queue.get(job['job_key'])['lease_token'], job['lease_token'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        with self.assertRaises(LeaseLost):
            store_linked_resource(self.repo, job, self.document)
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT document FROM linked_resources').fetchone()['document'])

    def test_daily_recheck_is_shared_across_sources(self):
        register_link(self.repo, 'source', self.origin, self.parent, self.url)
        job = self.queue.claim(['document_links']); store_linked_resource(self.repo, job, self.document); self.queue.finish(job)
        with self.repo.connection() as db:
            db.execute('UPDATE linked_resources SET checked_at=0')
        self.assertEqual(register_link(self.repo, 'source', self.origin, self.parent, self.url), 1)
        self.assertEqual(register_link(self.repo, 'other-source', {**self.origin, 'id': 4}, self.parent, self.url), 0)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM linked_resources').fetchone()['n'], 1)

    def test_unchanged_recheck_does_not_repeat_completed_attachment(self):
        register_link(self.repo, 'source', self.origin, self.parent, self.url)
        fetch = self.queue.claim(['document_links'])
        store_linked_resource(self.repo, fetch, self.document); self.queue.finish(fetch)
        attach = self.queue.claim(['document_link_attach']); self.queue.finish(attach)
        with self.repo.connection() as db:
            db.execute('UPDATE linked_resources SET checked_at=0')
        register_link(self.repo, 'source', self.origin, self.parent, self.url)
        fetch = self.queue.claim(['document_links'])
        store_linked_resource(self.repo, fetch, self.document); self.queue.finish(fetch)
        self.assertIsNone(self.queue.claim(['document_link_attach']))
        register_link(self.repo, 'source', self.origin, self.parent, self.url)
        self.assertIsNone(self.queue.claim(['document_link_attach']))

    def test_changed_bytes_queue_attachment_while_previous_version_is_running(self):
        register_link(self.repo, 'source', self.origin, self.parent, self.url)
        fetch = self.queue.claim(['document_links'])
        store_linked_resource(self.repo, fetch, self.document); self.queue.finish(fetch)
        previous = self.queue.claim(['document_link_attach'])
        with self.repo.connection() as db:
            db.execute('UPDATE linked_resources SET checked_at=0')
        register_link(self.repo, 'source', self.origin, self.parent, self.url)
        fetch = self.queue.claim(['document_links'])
        updated = {**self.document, 'archive_key': 'source/' + 'b' * 64, 'sha256': 'b' * 64}
        store_linked_resource(self.repo, fetch, updated); self.queue.finish(fetch)
        current = self.queue.claim(['document_link_attach'])
        self.assertNotEqual(previous['job_key'], current['job_key'])
        self.assertEqual(attachment_resource(self.repo, current)[1]['archive_key'], updated['archive_key'])
        self.assertEqual(self.queue.get(previous['job_key'])['lease_token'], previous['lease_token'])

    def test_publisher_reverting_to_previous_bytes_updates_attachment(self):
        for digest in ('a', 'b', 'a'):
            with self.repo.connection() as db:
                db.execute('UPDATE linked_resources SET checked_at=0')
            register_link(self.repo, 'source', self.origin, self.parent, self.url)
            fetch = self.queue.claim(['document_links'])
            document = {**self.document, 'archive_key': 'source/' + digest * 64, 'sha256': digest * 64}
            store_linked_resource(self.repo, fetch, document); self.queue.finish(fetch)
            attach = self.queue.claim(['document_link_attach'])
            self.assertIsNotNone(attach)
            self.queue.finish(attach)

    def test_shared_download_preserves_attachment_source(self):
        register_link(self.repo, 'source', self.origin, self.parent, self.url)
        register_link(self.repo, 'other-source', {**self.origin, 'id': 4}, self.parent, self.url)
        fetch = self.queue.claim(['document_links'])
        store_linked_resource(self.repo, fetch, self.document)
        sources = []
        for _ in range(2):
            attach = self.queue.claim(['document_link_attach'])
            payload, _ = attachment_resource(self.repo, attach)
            sources.append(payload['source_id'])
            self.queue.finish(attach)
        self.assertEqual(sorted(sources), ['other-source', 'source'])

    def test_new_collection_clock_bypasses_fresh_resource_cache(self):
        import time
        register_link(self.repo, 'source', self.origin, self.parent, self.url)
        job = self.queue.claim(['document_links'])
        store_linked_resource(self.repo, job, self.document); self.queue.finish(job)
        now = int(time.time())
        with self.repo.connection() as db:
            db.execute('UPDATE linked_resources SET checked_at=?', (now - 10,))
        self.assertEqual(register_link(self.repo, 'source', self.origin, self.parent, self.url,
                                       refresh_after=now - 1), 1)

    def test_origin_and_fetch_handoff_rollback_together(self):
        with self.assertRaises(ValueError):
            with self.repo.connection() as db:
                register_link(self.repo, 'source', self.origin, self.parent, self.url, transaction=db)
                raise ValueError('Simulated transaction interruption')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM linked_resource_origins').fetchone()['n'], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM worker_jobs').fetchone()['n'], 0)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PostgresLinkedResourceTest(LinkedResourceTest):
    def setUp(self):
        import uuid
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        super().setUp()
        schema = 'test_links_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
        self.queue = JobQueue(self.repo)
        self._origins()

    def test_concurrent_origins_schedule_only_one_fetch(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier = Barrier(4)
        def schedule(number):
            barrier.wait()
            return register_link(self.repo, 'other-source' if number == 4 else 'source', {'id': number, 'url': self.origin['url'] + str(number)},
                                 self.parent, target)
        with ThreadPoolExecutor(max_workers=4) as executor:
            for batch in range(10):
                target = self.url + '&batch=' + str(batch)
                self.assertEqual(sum(executor.map(schedule, range(1, 5))), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM linked_resource_origins').fetchone()['n'], 40)
            self.assertEqual(db.execute("SELECT COUNT(*) n FROM worker_jobs WHERE kind='document_links'").fetchone()['n'], 10)
        job = self.queue.claim(['document_links'])
        store_linked_resource(self.repo, job, {**self.document, 'url': job['payload']['url']})
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) n FROM worker_jobs WHERE kind='document_link_attach'").fetchone()['n'], 4)

    def test_distinct_notices_on_same_publication_page_keep_both_origins(self):
        for identifier in ('1/2026', '2/2026'):
            register_link(self.repo, 'source', {**self.origin, 'notice_identifiers': [{'identifier': identifier}]},
                          self.parent, self.url)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM linked_resource_origins').fetchone()['n'], 2)

    def test_legacy_duplicates_merge_without_losing_provenance_or_cached_content(self):
        import json
        from app.download_recovery import consolidate_downloads
        a, b = 'a' * 64, 'b' * 64
        with self.repo.connection() as db:
            for key, source in ((a, 'source'), (b, 'other-source')):
                db.execute('INSERT INTO linked_resources(resource_key,source_id,url) VALUES (?,?,?)', (key, source, self.url))
            db.execute('UPDATE linked_resources SET document=?,checked_at=100 WHERE resource_key=?', (json.dumps(self.document), b))
            db.execute('INSERT INTO linked_resource_origins VALUES (?,?,?,?,?)', ('first', a, 1, self.origin['url'], self.parent))
            db.execute('INSERT INTO linked_resource_origins VALUES (?,?,?,?,?)', ('second', b, 4, self.origin['url'], self.parent))
        for key in (a, b):
            self.queue.enqueue('document_links', 'documenturl:' + key, {'resource_key': key, 'url': self.url})
        self.queue.enqueue('document_link_attach', 'old-attachment', {'resource_key': b, 'origin_key': 'second'})
        result = consolidate_downloads(self.repo, apply=True)
        self.assertEqual(result['duplicate_fetches_cancelled'], 1)
        self.assertEqual(result['origins_moved'], 1)
        self.assertEqual(self.queue.get('documenturl:' + b)['state'], 'cancelled')
        self.assertEqual(self.queue.get('old-attachment')['payload']['resource_key'], a)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM linked_resources').fetchone()['n'], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM linked_resource_origins').fetchone()['n'], 2)
            self.assertEqual(db.execute('SELECT checked_at FROM linked_resources WHERE resource_key=?', (a,)).fetchone()['checked_at'], 100)
        self.assertEqual(consolidate_downloads(self.repo, apply=True)['duplicate_fetches_cancelled'], 0)

    def test_legacy_recovery_refuses_active_download_leases(self):
        from app.download_recovery import consolidate_downloads
        self.queue.enqueue('document_links', 'live', {})
        self.queue.claim(['document_links'])
        with self.assertRaises(RuntimeError):
            consolidate_downloads(self.repo, apply=True)
