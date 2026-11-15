"""Exercise real PostgreSQL transactions, corruption and bounded observation hydration."""
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import time
import unittest
import uuid

import psycopg
from psycopg import sql

from app import postgres
from app.observation_content import StorageCodecError, storage_policy
from app.observation_storage import (
    StorageContention, prepare_storage, store_observation, load_observation, recheck_observation,
)
from app.observation_storage_schema import SCHEMA, POSTGRES
from test_observation_content import fixture_bytes


class TracedConnection(postgres.Connection):
    def __init__(self, raw):
        super().__init__(raw)
        self.queries = []

    def execute(self, query, params=()):
        self.queries.append(query)
        return super().execute(query,params)


class ReorderedSlotConnection(TracedConnection):
    def execute(self,query,params=()):
        if query.startswith('SELECT ordinal,byte_offset'):
            query='SELECT * FROM ('+query+') AS actual_page ORDER BY ordinal DESC'
        return super().execute(query,params)


class ObservationStorageTest(unittest.TestCase):
    def setUp(self):
        self.url=os.environ.get('DENTRO_TEST_DATABASE_URL')
        if not self.url:
            raise RuntimeError('DENTRO_TEST_DATABASE_URL must identify an isolated PostgreSQL test database')
        self.schema='st04_'+uuid.uuid4().hex
        with psycopg.connect(self.url) as raw:
            raw.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
            raw.execute(sql.SQL('SET search_path TO {},pg_catalog,pg_temp').format(sql.Identifier(self.schema)))
            raw.execute(postgres.SCHEMA)
            raw.execute('CREATE TABLE ingestion_schema_versions(version INTEGER PRIMARY KEY,description TEXT)')
            raw.execute(postgres.DOCUMENT_REFERENCE_SCHEMA+postgres.POSTGRES_DOCUMENT_REFERENCES)
            raw.execute(SCHEMA+POSTGRES)
            raw.execute(postgres.OBSERVATION_LISTING_SCHEMA)
            raw.execute('CREATE TABLE storage_test_outbox(observation_id BIGINT REFERENCES source_observations(id))')
            policy_id,policy=storage_policy()
            raw.execute('INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES(%s,%s)',
                        (policy_id,json.dumps(policy,sort_keys=True,ensure_ascii=True,separators=(',',':'))))
            raw.execute("UPDATE observation_storage_control SET mode='mixed',revision=1,write_policy_id=%s",(policy_id,))

    @contextmanager
    def connection(self):
        with psycopg.connect(self.url,row_factory=postgres.row_factory,
                             options='-csearch_path='+self.schema+',pg_catalog,pg_temp') as raw:
            raw.execute('BEGIN')
            yield TracedConnection(raw)

    def prepare(self,label='one',text=None):
        body='identical retained text '*250 if text is None else text
        return prepare_storage(json.dumps({'label':label,'url':'https://official.invalid/notice','documents':[
            {'url':'https://official.invalid/edital.pdf','sha256':'a'*64,'pages':[{'page':1,'text':body}]}]}).encode())

    def run_id(self,db,source='official'):
        return db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES(?,?,?,?)',
                          (source,'partial','2026-11-15T00:00:00Z','{}')).lastrowid

    def save(self,prepared=None,source='official'):
        p=self.prepare() if prepared is None else prepared
        with self.connection() as db:
            return store_observation(db,p,self.run_id(db,source))

    def counts(self):
        with self.connection() as db:
            return tuple(db.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in
                         ('source_runs','source_observations','observation_snapshots','observation_text_blobs'))

    def assert_code(self,code,operation):
        with self.assertRaises(StorageCodecError) as caught:
            operation()
        self.assertEqual(caught.exception.code,code)

    def test_repeated_snapshot_shares_content_without_reusing_event_or_source(self):
        p=self.prepare();a=self.save(p,'first');b=self.save(p,'second')
        self.assertNotEqual(a.observation_id,b.observation_id)
        self.assertEqual(self.counts(),(2,2,1,1))
        with self.connection() as db:
            self.assertEqual(load_observation(db,a.observation_id,'first').raw,p.original_text.encode())
            self.assertEqual(load_observation(db,b.observation_id,'second').raw,p.original_text.encode())
            origins=db.execute('SELECT DISTINCT source_id FROM source_document_references ORDER BY source_id').fetchall()
            self.assertEqual([r['source_id'] for r in origins],['first','second'])

    def test_different_snapshots_share_only_the_identical_literal(self):
        self.save(self.prepare('one'));self.save(self.prepare('two'))
        self.assertEqual(self.counts(),(2,2,2,1))

    def test_default_inline_mode_preserves_complete_text_without_content_inserts(self):
        p=self.prepare()
        with self.connection() as db:
            db.execute("UPDATE observation_storage_control SET mode='inline_only',write_policy_id=NULL")
            result=store_observation(db,p,self.run_id(db))
            self.assertEqual(result.storage_version,1)
        with self.connection() as db:
            self.assertEqual(load_observation(db,result.observation_id,'official').raw,p.original_text.encode())
        self.assertEqual(self.counts(),(1,1,0,0))

    def test_caller_owns_commit_visibility_and_failure_rolls_back_all_effects(self):
        p=self.prepare()
        with self.connection() as writer,self.connection() as observer:
            stored=store_observation(writer,p,self.run_id(writer))
            writer.execute('INSERT INTO storage_test_outbox VALUES(?)',(stored.observation_id,))
            self.assertEqual(observer.execute('SELECT count(*) FROM source_observations').fetchone()[0],0)
            self.assertEqual(observer.execute('SELECT count(*) FROM storage_test_outbox').fetchone()[0],0)
            writer.raw.commit()
            self.assertEqual(observer.execute('SELECT id FROM source_observations').fetchone()[0],stored.observation_id)
            self.assertEqual(observer.execute('SELECT count(*) FROM storage_test_outbox').fetchone()[0],1)
        with self.assertRaisesRegex(RuntimeError,'injected'),self.connection() as db:
            pending=store_observation(db,self.prepare('rollback'),self.run_id(db))
            db.execute('INSERT INTO storage_test_outbox VALUES(?)',(pending.observation_id,))
            raise RuntimeError('injected caller failure')
        self.assertEqual(self.counts(),(1,1,1,1))
        with self.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM storage_test_outbox').fetchone()[0],1)

    def test_two_connections_race_snapshot_then_retry_once_without_partial_prefix(self):
        p=self.prepare()
        with self.connection() as first,self.connection() as second:
            a=store_observation(first,p,self.run_id(first))
            second_run=self.run_id(second,'second')
            start=time.monotonic()
            with self.assertRaises(StorageContention):
                store_observation(second,p,second_run)
            self.assertLess(time.monotonic()-start,1)
            self.assertEqual(second.execute('SELECT count(*) FROM source_runs WHERE id=?',(second_run,)).fetchone()[0],0)
            first.raw.commit()
            b=store_observation(second,p,self.run_id(second,'second'))
            self.assertNotEqual(a.observation_id,b.observation_id)
        self.assertEqual(self.counts(),(2,2,1,1))

    def test_two_different_roots_contend_on_shared_blob_without_deadlock(self):
        with self.connection() as first,self.connection() as second:
            store_observation(first,self.prepare('first'),self.run_id(first))
            with self.assertRaises(StorageContention):
                store_observation(second,self.prepare('second'),self.run_id(second))
            first.raw.commit()
            store_observation(second,self.prepare('second'),self.run_id(second))
        self.assertEqual(self.counts(),(2,2,2,1))

    def test_noncooperating_unique_write_times_out_and_aborts_prefix(self):
        p=self.prepare();row=p.blob_rows[0]
        with self.connection() as first,self.connection() as second:
            first.execute('INSERT INTO observation_text_blobs(blob_sha256,kind,literal,literal_bytes) VALUES(?,?,?,?)',row)
            run=self.run_id(second)
            start=time.monotonic()
            with self.assertRaises(StorageContention):
                store_observation(second,p,run)
            duration=time.monotonic()-start
            self.assertGreaterEqual(duration,.8)
            self.assertLess(duration,2.5)
            self.assertEqual(second.execute('SELECT count(*) FROM source_runs').fetchone()[0],0)
            first.raw.rollback()
        self.assertEqual(self.counts(),(0,0,0,0))

    def test_existing_corrupt_blob_is_rejected_without_overwriting_it(self):
        p=self.prepare();key,kind,literal,size=p.blob_rows[0]
        changed=literal.replace('identical','different',1)
        self.assertEqual(len(changed.encode()),size)
        with self.connection() as db:
            db.execute('INSERT INTO observation_text_blobs(blob_sha256,kind,literal,literal_bytes) VALUES(?,?,?,?)',
                       (key,kind,changed,size))
        with self.connection() as db:
            self.assert_code('storage_integrity_error',lambda:store_observation(db,p,self.run_id(db)))
            self.assertEqual(db.execute('SELECT literal FROM observation_text_blobs').fetchone()[0],changed)
        self.assertEqual(self.counts(),(0,0,0,1))

    def test_load_and_reuse_reject_privileged_blob_corruption(self):
        p=self.prepare();saved=self.save(p)
        with self.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            key,kind,literal,size=p.blob_rows[0]
            db.execute('UPDATE observation_text_blobs SET literal=? WHERE blob_sha256=?',
                       (literal.replace('identical','different',1),key))
        with self.connection() as db:
            self.assert_code('storage_integrity_error',lambda:load_observation(db,saved.observation_id,'official'))
        with self.connection() as db:
            self.assert_code('storage_integrity_error',lambda:store_observation(db,p,self.run_id(db)))
        self.assertEqual(self.counts(),(1,1,1,1))

    def test_missing_blob_is_unavailable_and_reuse_does_not_silently_repair(self):
        p=self.prepare();saved=self.save(p)
        with self.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute('DELETE FROM observation_text_blobs WHERE blob_sha256=?',(p.blob_rows[0][0],))
        with self.connection() as db:
            self.assert_code('storage_unavailable',lambda:load_observation(db,saved.observation_id,'official'))
        with self.connection() as db:
            self.assert_code('storage_unavailable',lambda:store_observation(db,p,self.run_id(db)))
        with self.connection() as db:
            self.assert_code('storage_unavailable',lambda:store_observation(db,self.prepare('new-snapshot'),self.run_id(db)))
        self.assertEqual(self.counts(),(1,1,1,0))

    def test_source_scope_and_digest_cannot_be_used_as_an_observation_capability(self):
        saved=self.save()
        with self.connection() as db:
            self.assert_code('storage_unavailable',lambda:load_observation(db,saved.observation_id,'foreign'))
            with self.assertRaises(ValueError):load_observation(db,'a'*64,'official')
            with self.assertRaises(ValueError):load_observation(db,saved.observation_id,None)

    def test_inline_conversion_preserves_identity_and_invalidates_old_read_token(self):
        p=self.prepare()
        with self.connection() as db:
            run=self.run_id(db)
            old=db.execute('INSERT INTO source_observations(run_id,payload) VALUES(?,?) RETURNING id',(run,p.original_text)).fetchone()[0]
            previous=load_observation(db,old,'official')
        with self.connection() as db:
            converted=store_observation(db,p,run,previous.token)
            self.assertEqual(converted.observation_id,old)
            self.assertEqual(converted.storage_generation,1)
        with self.connection() as db:
            self.assert_code('storage_changed',lambda:recheck_observation(db,previous.token))
        self.assertEqual(self.counts(),(1,1,1,1))

    def test_parent_change_invalidates_token_and_same_event_cannot_change_original_bytes(self):
        p=self.prepare();saved=self.save(p)
        with self.connection() as db:loaded=load_observation(db,saved.observation_id,'official')
        with self.connection() as db:db.execute("UPDATE source_runs SET status='failed' WHERE id=?",(loaded.token.run_id,))
        with self.connection() as db:
            self.assert_code('storage_changed',lambda:recheck_observation(db,loaded.token))
        with self.connection() as db,self.assertRaises(ValueError):
            store_observation(db,self.prepare('changed'),loaded.token.run_id,loaded.token)

    def test_loader_batches_slots_and_blobs_and_never_writes_on_read(self):
        raw=json.dumps({'documents':[{'pages':[{'page':i+1,'text':str(i)+'x'*4100} for i in range(130)]}]}).encode()
        p=prepare_storage(raw);saved=self.save(p)
        before=self.counts()
        with self.connection() as db:
            loaded=load_observation(db,saved.observation_id,'official')
            self.assertEqual(loaded.raw,raw)
            self.assertLessEqual(len(db.queries),9)
            self.assertEqual(sum('FROM observation_text_blobs' in q for q in db.queries),2)
            self.assertEqual(sum('SELECT ordinal,byte_offset' in q for q in db.queries),2)
        self.assertEqual(self.counts(),before)

    def test_unverified_prepared_input_is_refused_and_success_restores_lock_timeout(self):
        p=self.prepare()
        with self.connection() as db:
            run=self.run_id(db)
            with self.assertRaises(ValueError):store_observation(db,p.content,run)
            with self.assertRaises(ValueError):store_observation(db,replace(p,seal=object()),run)
            db.execute("SET LOCAL lock_timeout='7s'")
            store_observation(db,p,run)
            self.assertEqual(db.execute("SELECT current_setting('lock_timeout')").fetchone()[0],'7s')

    def test_control_shared_try_lock_is_nonblocking(self):
        key=int.from_bytes(hashlib.sha256(b'dentro:observation-storage-lock:v1\0control\0singleton').digest()[:8],'big',signed=True)
        with self.connection() as first,self.connection() as second:
            first.execute('SELECT pg_advisory_xact_lock(?)',(key,))
            with self.assertRaises(StorageContention):store_observation(second,self.prepare(),self.run_id(second))
            self.assertEqual(second.execute('SELECT count(*) FROM source_runs').fetchone()[0],0)

    def test_actual_repository_adapter_and_schema_registration_remain_compatible(self):
        schema='st04_repository_'+uuid.uuid4().hex
        with psycopg.connect(self.url) as raw:
            raw.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        url=psycopg.conninfo.make_conninfo(self.url,options='-csearch_path='+schema)
        repo=postgres.PostgresRepository(url)
        p=self.prepare()
        with repo.connection() as db:
            saved=store_observation(db,p,self.run_id(db))
        postgres.PostgresRepository(url)
        with repo.connection() as db:
            loaded=load_observation(db,saved.observation_id,'official')
            self.assertEqual(saved.storage_version,1)
            self.assertEqual(loaded.raw,p.original_text.encode())
            self.assertEqual(db.execute('SELECT fingerprint FROM application_schema_state').fetchone()[0],
                             postgres.schema_contract()['fingerprint'])

    def test_corrupt_numeric_size_is_rejected_before_fetching_large_blob_bodies(self):
        p=self.prepare();saved=self.save(p)
        with self.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute('UPDATE observation_snapshots SET original_bytes=1')
        with self.connection() as db:
            self.assert_code('storage_budget_exceeded',lambda:load_observation(db,saved.observation_id,'official'))
        with self.connection() as db:
            self.assert_code('storage_integrity_error',lambda:store_observation(db,p,self.run_id(db)))

    def test_missing_control_or_changed_registered_policy_never_selects_legacy_fallback(self):
        saved=self.save()
        with self.connection() as db:loaded=load_observation(db,saved.observation_id,'official')
        with self.connection() as db:db.execute('DELETE FROM observation_storage_control')
        with self.connection() as db:
            self.assert_code('storage_unsupported_format',lambda:load_observation(db,saved.observation_id,'official'))
        with self.connection() as db:
            self.assert_code('storage_unsupported_format',lambda:store_observation(db,self.prepare(),self.run_id(db)))
        with self.connection() as db:
            self.assert_code('storage_unsupported_format',lambda:recheck_observation(db,loaded.token))

    def test_corrupt_root_and_manifest_are_rejected_without_repair(self):
        p=self.prepare();saved=self.save(p)
        with self.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute("UPDATE observation_snapshot_strings SET json_pointer='/documents/0/url'")
        with self.connection() as db:
            self.assert_code('storage_integrity_error',lambda:load_observation(db,saved.observation_id,'official'))
        with self.connection() as db:
            self.assert_code('storage_integrity_error',lambda:store_observation(db,p,self.run_id(db)))
        with self.connection() as db:
            self.assertEqual(db.execute('SELECT json_pointer FROM observation_snapshot_strings').fetchone()[0],'/documents/0/url')

    def test_unbounded_or_noncanonical_policy_descriptor_is_not_loaded_as_trusted(self):
        saved=self.save()
        with self.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute('UPDATE observation_storage_policies SET descriptor=?',(json.dumps({'unrelated':'x'*65536}),))
        with self.connection() as db:
            self.assert_code('storage_unsupported_format',lambda:load_observation(db,saved.observation_id,'official'))

    def test_legacy_inline_duplicate_keys_are_not_silently_reencoded_or_migrated(self):
        raw=' {"url":"https://official.invalid/old","a":1,"a":2} \r\n'
        with self.connection() as db:
            run=self.run_id(db)
            observed=db.execute('INSERT INTO source_observations(run_id,payload) VALUES(?,?) RETURNING id',(run,raw)).fetchone()[0]
        with self.connection() as db:
            loaded=load_observation(db,observed,'official')
            self.assertEqual(loaded.raw,raw.encode())
            recheck_observation(db,loaded.token)
            with self.assertRaises(ValueError):recheck_observation(db,replace(loaded.token,binding=()))

    def test_existing_root_with_conflicting_digest_identity_is_not_overwritten(self):
        p=self.prepare();self.save(p)
        with self.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute('UPDATE observation_snapshots SET snapshot_id=?',('b'*64,))
        with self.connection() as db:
            self.assert_code('storage_integrity_error',lambda:store_observation(db,p,self.run_id(db)))
            self.assertEqual(db.execute('SELECT snapshot_id FROM observation_snapshots').fetchone()[0],'b'*64)

    def test_missing_retained_root_is_not_silently_recreated(self):
        p=self.prepare();saved=self.save(p)
        with self.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute('DELETE FROM observation_snapshots WHERE snapshot_id=?',(p.content.snapshot_id,))
        with self.connection() as db:
            self.assert_code('storage_unavailable',lambda:load_observation(db,saved.observation_id,'official'))
        with self.connection() as db:
            self.assert_code('storage_unavailable',lambda:store_observation(db,p,self.run_id(db)))
        self.assertEqual(self.counts(),(1,1,0,1))

    def test_shorter_existing_lock_budget_is_not_relaxed(self):
        p=self.prepare()
        with self.connection() as first,self.connection() as second:
            first.execute('INSERT INTO observation_text_blobs(blob_sha256,kind,literal,literal_bytes) VALUES(?,?,?,?)',p.blob_rows[0])
            second.execute("SET LOCAL lock_timeout='50ms'")
            run=self.run_id(second)
            start=time.monotonic()
            with self.assertRaises(StorageContention):store_observation(second,p,run)
            self.assertLess(time.monotonic()-start,.5)
            first.raw.rollback()

    def test_rechecking_busy_observation_uses_nowait_and_aborts_caller_prefix(self):
        p=self.prepare();saved=self.save(p)
        with self.connection() as db:loaded=load_observation(db,saved.observation_id,'official')
        with self.connection() as first,self.connection() as second:
            first.execute('SELECT id FROM source_observations WHERE id=? FOR UPDATE',(saved.observation_id,))
            extra=self.run_id(second,'uncommitted-prefix')
            with self.assertRaises(StorageContention):recheck_observation(second,loaded.token)
            self.assertEqual(second.execute('SELECT count(*) FROM source_runs WHERE id=?',(extra,)).fetchone()[0],0)

    def test_reordered_real_sql_slot_batches_load_and_reuse_by_declared_ordinal(self):
        raw=json.dumps({'documents':[{'pages':[{'text':str(i)+'x'*4100} for i in range(130)]}]}).encode()
        p=prepare_storage(raw);saved=self.save(p)
        with self.connection() as db:
            reordered=ReorderedSlotConnection(db.raw)
            self.assertEqual(load_observation(reordered,saved.observation_id,'official').raw,raw)
            other=store_observation(reordered,p,self.run_id(reordered,'second'))
            self.assertNotEqual(other.observation_id,saved.observation_id)
        self.assertEqual(self.counts(),(2,2,1,130))

    def test_all_frozen_unicode_escape_vectors_roundtrip_through_postgres(self):
        manifest=json.loads((Path(__file__).resolve().parents[2]/'docs/specs/observation-storage-v1-fixtures.json').read_text())
        for fixture in manifest['fixtures']:
            with self.subTest(fixture=fixture['name']):
                raw=fixture_bytes(fixture)
                p=prepare_storage(raw);saved=self.save(p)
                with self.connection() as db:
                    loaded=load_observation(db,saved.observation_id,'official')
                    self.assertEqual(loaded.raw,raw)
                    self.assertEqual(loaded.token.original_sha256,fixture['expected']['original_sha256'])

    def test_late_batch_corruption_rolls_back_previously_inserted_blob_batches(self):
        raw=json.dumps({'documents':[{'pages':[{'text':str(i)+'x'*4100} for i in range(130)]}]}).encode()
        p=prepare_storage(raw)
        key,kind,literal,size=p.blob_rows[-1]
        corrupted=literal.replace('x','y',1)
        with self.connection() as db:
            db.execute('INSERT INTO observation_text_blobs(blob_sha256,kind,literal,literal_bytes) VALUES(?,?,?,?)',
                       (key,kind,corrupted,size))
        with self.connection() as db:
            self.assert_code('storage_integrity_error',lambda:store_observation(db,p,self.run_id(db)))
            self.assertEqual(db.execute('SELECT literal FROM observation_text_blobs').fetchone()[0],corrupted)
        self.assertEqual(self.counts(),(0,0,0,1))

    def test_oversized_legacy_row_is_preserved_without_fetching_its_complete_body(self):
        maximum=storage_policy()[1]['maximum_record_bytes']
        with self.connection() as db:
            run=self.run_id(db)
            observed=db.execute('''INSERT INTO source_observations(run_id,payload)
                VALUES(?,'{"unknown":"' || repeat('x',?) || '"}') RETURNING id''',(run,maximum)).fetchone()[0]
        with self.connection() as db:
            self.assert_code('storage_budget_exceeded',lambda:load_observation(db,observed,'official'))
            self.assertTrue(db.execute('SELECT octet_length(payload)>? FROM source_observations WHERE id=?',
                                       (maximum,observed)).fetchone()[0])
        self.assertEqual(self.counts(),(1,1,0,0))


if __name__=='__main__':
    unittest.main()
