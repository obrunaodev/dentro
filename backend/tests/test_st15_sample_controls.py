"""Exercise growth and incompressible literal controls in a disposable ST15 schema."""
import hashlib
import json
import os
from pathlib import Path
import unittest

import psycopg

import test_observation_reads as reads
from app.job_queue import JobQueue
from app.observation_content import storage_policy
from app.observation_storage import load_observation, prepare_storage, store_observation
from app.observation_storage_conversion import commit_conversion, prepare_conversion, start_conversion
from app.observation_storage_migration import create_plan


@unittest.skipUnless(os.environ.get('ST15_SYSTEM_IDENTIFIER'), 'requires an isolated ST15 fixture')
class ST15Controls(unittest.TestCase):
    add = reads.ObservationReadsTest.add
    payload = reads.ObservationReadsTest.payload

    def test_growth_and_nonrepeating_controls(self):
        from tools.normalize_observations import MigrationRepository
        from tools.qualify_observation_sample import guard_fixture
        guard_fixture()
        reads.ObservationReadsTest.setUp(self)
        expected = []
        heavy = json.dumps(self.payload(text='heavy text ' * 1000), ensure_ascii=False)
        for index in range(10):
            identity, run = self.add(raw=heavy, source='st15-origin-' + str(index))
            expected.append((identity, run, 'st15-origin-' + str(index), heavy))
        for index in range(2):
            text = ''.join(hashlib.sha256(f'{index}:{i}'.encode()).hexdigest() for i in range(200))
            raw = json.dumps(self.payload(text=text), ensure_ascii=False)
            identity, run = self.add(raw=raw, source='st15-negative-' + str(index))
            expected.append((identity, run, 'st15-negative-' + str(index), raw))
        raw = json.dumps({'url': 'https://st15.invalid/small', 'rejected': True})
        identity, run = self.add(raw=raw, source='st15-small')
        expected.append((identity, run, 'st15-small', raw))
        user = self.repo.create_user('st15-synthetic-user', 'fixture-password')
        queue = JobQueue(self.repo)
        queue.enqueue('fixture', 'st15-held', {'source_id': 'st15-origin-0'})
        queue.claim(['fixture'])
        with self.repo.connection() as db:
            db.execute("INSERT INTO opportunities VALUES('st15-saved','{}','review')")
            db.execute("INSERT INTO saved VALUES(?,'st15-saved')", (user,))
            db.execute("INSERT INTO documents(id,user_id,title,path) VALUES('st15-private',?,'Private','not-read')", (user,))
            protected = {table: [dict(row) for row in db.execute('SELECT * FROM '+table)]
                for table in ('users','documents','saved','worker_jobs')}
            db.raw.execute((Path(__file__).resolve().parents[2] / 'deploy/sql/page-validation-roles.sql').read_text())
            db.raw.execute((Path(__file__).resolve().parents[2] / 'deploy/sql/storage-write-roles.sql').read_text())
            db.raw.execute('''DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='st15_runtime') THEN
                CREATE ROLE st15_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
                END IF; END $$; GRANT dentro_storage_runtime TO st15_runtime''')
        migrator_url = psycopg.conninfo.make_conninfo(os.environ['DENTRO_TEST_DATABASE_URL'],
            user='dentro_candidate_migration_v1', options='-csearch_path='+self.schema)
        repo = MigrationRepository(migrator_url)
        policy = storage_policy()[0]
        plan = create_plan(repo, 'st15-controls', 'st15-synthetic')
        identity = plan['migration_id']
        start_conversion(repo, identity, 'st15-controls', 'st15-synthetic', policy)
        with self.assertRaises(ValueError):
            prepare_conversion(repo, identity, 'st15-controls', 'st15-synthetic', '0'*64, 0)
        result = commit_conversion(repo, prepare_conversion(repo, identity, 'st15-controls', 'st15-synthetic', policy, 0))
        self.assertEqual([item['outcome'] for item in result['outcomes']], ['converted']*12 + ['unchanged_small'])
        runtime_url = psycopg.conninfo.make_conninfo(os.environ['DENTRO_TEST_DATABASE_URL'],
            user='st15_runtime', options='-csearch_path='+self.schema)
        runtime = MigrationRepository(runtime_url)
        new_raw = json.dumps(self.payload(text='new text after migration ' * 300), ensure_ascii=False)
        with runtime.connection() as db:
            db.execute('BEGIN')
            new_id = store_observation(db, prepare_storage(new_raw), expected[0][1]).observation_id
        expected.append((new_id, expected[0][1], expected[0][2], new_raw))
        with self.repo.connection() as db:
            for identity, run, source, raw in expected:
                actual = load_observation(db, identity, source)
                self.assertEqual((actual.token.run_id, actual.raw), (run, raw.encode()))
            growth = db.execute('''SELECT count(*) AS events,count(DISTINCT payload_snapshot_id) AS snapshots
                FROM source_observations WHERE id<=?''', (expected[9][0],)).fetchone()
            self.assertEqual((growth['events'], growth['snapshots']), (10, 1))
            self.assertEqual(db.execute('SELECT count(*) FROM observation_text_blobs').fetchone()[0], 4)
            for identity, _, _, raw in expected[10:12]:
                row = db.execute('''SELECT octet_length(o.payload) AS projection,octet_length(s.template) AS template,
                    octet_length(b.literal) AS literal,octet_length(s.snapshot_id)+octet_length(s.policy_id)+
                    octet_length(s.original_sha256)+octet_length(s.template_sha256)+40 AS snapshot_meta,
                    octet_length(t.snapshot_id)+octet_length(t.blob_sha256)+octet_length(t.json_pointer)+8 AS slot_meta,
                    octet_length(b.blob_sha256)+octet_length(b.kind)+12 AS blob_meta,
                    4+8+octet_length(o.payload_storage_policy_id)+octet_length(o.original_payload_sha256)+
                    octet_length(o.payload_projection_sha256)+octet_length(o.payload_snapshot_id) AS binding,
                    8+8+octet_length(k.canonical_policy)+octet_length(k.original_sha256)+8+
                    octet_length(k.semantic_sha256) AS listing
                    FROM source_observations o JOIN observation_snapshots s ON s.snapshot_id=o.payload_snapshot_id
                    JOIN observation_snapshot_strings t ON t.snapshot_id=s.snapshot_id
                    JOIN observation_text_blobs b ON b.blob_sha256=t.blob_sha256
                    JOIN observation_listing_keys k ON k.observation_id=o.id WHERE o.id=?''', (identity,)).fetchone()
                total = sum(row.values())
                overhead = total - len(raw.encode())
                self.assertLessEqual(overhead, max(len(raw.encode()) * .1, 4096))
                print(json.dumps({'negative_id':identity,'raw_bytes':len(raw.encode()),'logical_bytes':total,'overhead':overhead}))
            self.assertEqual(db.execute('SELECT payload_storage_version FROM source_observations WHERE id=?', (expected[12][0],)).fetchone()[0], 1)
            self.assertEqual(protected, {table: [dict(row) for row in db.execute('SELECT * FROM '+table)]
                for table in ('users','documents','saved','worker_jobs')})
            references = {(r['digest'],r['observation_id'],r['source_id'],r['document_url'])
                for r in db.execute('SELECT digest,observation_id,source_id,document_url FROM source_document_references')}
            expected_refs = {('a'*64, identity, source, 'https://official.invalid/file.pdf')
                for identity, _, source, _ in expected if source != 'st15-small'}
            self.assertEqual(references, expected_refs)
        print(json.dumps({'growth_observations':10,'growth_snapshots':1,'blobs_total':4,'synthetic_references':len(references),'small_inline':True,'new_text_preserved':True,'private_saved_job_preserved':True}))


if __name__ == '__main__':
    unittest.main()
