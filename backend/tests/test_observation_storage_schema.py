"""Verify additive storage DDL with real PostgreSQL, without starting application services."""
from dataclasses import replace
import json
import os
import subprocess
import unittest
import uuid

from app.observation_content import prepare_observation, storage_policy
from app.observation_storage_schema import SCHEMA, POSTGRES
from app import postgres


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


class ObservationStorageSchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ.get('DENTRO_TEST_DATABASE_URL')
        if not cls.url or not cls.url.strip():
            raise RuntimeError('DENTRO_TEST_DATABASE_URL is required; use an isolated PostgreSQL test database')
        cls.schema = 'public'
        cls.sql('''DO $roles$ BEGIN
          IF to_regrole('dentro_application') IS NULL THEN CREATE ROLE dentro_application; END IF;
          IF to_regrole('dentro_page_validator') IS NULL THEN CREATE ROLE dentro_page_validator; END IF;
          END $roles$;''')

    @classmethod
    def sql(cls, query, succeeds=True):
        result = subprocess.run(['psql', '-X', '--dbname', cls.url, '-qAt', '-v', 'ON_ERROR_STOP=1'],
            input='SET standard_conforming_strings=on; SET search_path TO '+cls.schema+',pg_catalog,pg_temp;\n'+query,
            text=True, capture_output=True, timeout=30)
        if succeeds and result.returncode:
            raise AssertionError(result.stderr)
        if not succeeds and not result.returncode:
            raise AssertionError('PostgreSQL unexpectedly accepted invalid storage data')
        return result.stdout.strip() if succeeds else result.stderr

    def setUp(self):
        self.schema = 'st03_' + uuid.uuid4().hex
        type(self).schema = self.schema
        self.sql('CREATE SCHEMA '+self.schema+'; SET search_path TO '+self.schema+',pg_catalog,pg_temp;'+postgres.SCHEMA+'''
          CREATE TABLE ingestion_schema_versions(version INTEGER PRIMARY KEY,description TEXT NOT NULL);
          INSERT INTO source_runs(id,source_id,status,checked_at,result) VALUES(10,'official','partial','2026-11-14','{}');
          INSERT INTO source_observations(id,run_id,payload) VALUES(20,10,'{"url":"https://official.invalid/notice","legacy":"kept"}');
          INSERT INTO users(id,username,password_hash) VALUES(1,'fixture','not-a-real-password');
          INSERT INTO opportunities VALUES('kept','{}','confirmed');
          INSERT INTO saved VALUES(1,'kept');
        ''')
        self.original = self.sql('SELECT id,run_id,payload,xmin FROM source_observations ORDER BY id;')
        self.apply()

    def apply(self):
        self.sql(SCHEMA+POSTGRES)

    def prepared(self):
        raw = json.dumps({'url':'https://official.invalid/notice','documents':[
            {'url':'https://official.invalid/a.pdf','sha256':'a'*64,'pages':[{'page':1,'text':'retained '*600}]}]}).encode()
        return prepare_observation(raw)

    def content_sql(self, content=None, with_slots=True):
        c = self.prepared() if content is None else content
        policy_id, descriptor = storage_policy()
        query = 'INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES('+literal(policy_id)+','+literal(json.dumps(descriptor))+') ON CONFLICT DO NOTHING;'
        for blob in c.blobs:
            query += 'INSERT INTO observation_text_blobs(blob_sha256,kind,literal,literal_bytes) VALUES('+','.join(
                (literal(blob.blob_sha256),literal(blob.kind),literal(blob.literal.decode()),str(blob.literal_bytes)))+') ON CONFLICT DO NOTHING;'
        query += '''INSERT INTO observation_snapshots(snapshot_id,format_version,codec_version,policy_id,
            original_sha256,original_bytes,template,template_sha256,template_bytes,slot_count) VALUES('''+','.join(
                (literal(c.snapshot_id),'2','1',literal(c.policy_id),literal(c.original_sha256),str(c.original_bytes),
                 literal(c.template.decode()),literal(c.template_sha256),str(len(c.template)),str(len(c.slots))))+');'
        if with_slots:
            for slot in c.slots:
                query += self.slot_sql(c, slot)
        return query

    def slot_sql(self, content, slot):
        return 'INSERT INTO observation_snapshot_strings VALUES('+','.join((literal(content.snapshot_id),str(slot.ordinal),
            str(slot.byte_offset),literal(slot.json_pointer),literal(slot.blob_sha256)))+');'

    def enable(self):
        policy_id, _ = storage_policy()
        return "UPDATE observation_storage_control SET mode='mixed',revision=revision+1,write_policy_id="+literal(policy_id)+' WHERE id=1;'

    def bind_sql(self, content=None):
        c = self.prepared() if content is None else content
        return '''UPDATE source_observations SET payload_storage_version=2,payload_storage_policy_id='''+literal(c.policy_id)+''',
            original_payload_sha256='''+literal(c.original_sha256)+',payload_projection_sha256='+literal(c.template_sha256)+''',
            payload_snapshot_id='''+literal(c.snapshot_id)+',payload='+literal(c.template.decode())+' WHERE id=20;'

    def test_additive_apply_twice_preserves_payload_ids_private_links_and_xmin(self):
        self.apply()
        self.assertEqual(self.sql('SELECT id,run_id,payload,xmin FROM source_observations ORDER BY id;'),self.original)
        self.assertEqual(self.sql('SELECT user_id,opportunity_id FROM saved;'),'1|kept')
        self.assertEqual(self.sql('SELECT payload_storage_version,payload_storage_generation,payload_snapshot_id IS NULL FROM source_observations;'),'1|0|t')
        self.assertEqual(self.sql('SELECT mode,revision FROM observation_storage_control;'),'inline_only|0')
        self.assertEqual(self.sql('SELECT count(*) FROM observation_snapshots;'),'0')
        self.assertEqual(self.sql('SELECT count(*) FROM observation_text_blobs;'),'0')

    def test_legacy_insert_columns_stay_inline_and_source_json_cannot_select_format(self):
        payload=json.dumps({'url':'https://official.invalid/new','payload_storage_version':2,
                            'storage_format':2,'snapshot_id':'c'*64,'accepted':True})
        self.sql('INSERT INTO source_observations(run_id,payload) VALUES(10,'+literal(payload)+');')
        self.assertEqual(self.sql('SELECT payload_storage_version,payload_snapshot_id IS NULL FROM source_observations WHERE payload='+literal(payload)+';'),'1|t')
        self.assertEqual(self.sql('SELECT count(*) FROM observation_snapshots;'),'0')
        self.sql('UPDATE source_observations SET payload_storage_version=3 WHERE id=20;',False)
        self.assertEqual(self.sql('SELECT payload_storage_version FROM source_observations WHERE id=20;'),'1')

    def test_apply_to_empty_core_and_all_registered_current_scripts_twice(self):
        scripts=(postgres.SCHEMA+postgres.PLATFORM_SCHEMA+postgres.POSTGRES_ENROLLMENT_SCHEMA
            +postgres.DOCUMENT_REFERENCE_SCHEMA+postgres.POSTGRES_DOCUMENT_REFERENCES
            +postgres.SELECTION_SCHEMA+postgres.SELECTION_SECURITY+postgres.CONTINUITY_SCHEMA+postgres.CONTINUITY_SECURITY
            +postgres.RETIREMENT_SCHEMA+postgres.RETIREMENT_SECURITY+SCHEMA+POSTGRES+postgres.OBSERVATION_LISTING_SCHEMA
            +postgres.OBSERVATION_COMMIT_SCHEMA+postgres.OBSERVATION_MIGRATION_SCHEMA+postgres.OBSERVATION_CONVERSION_SCHEMA
            +postgres.OBSERVATION_REVERSE_SCHEMA+postgres.OBSERVATION_WRITE_SCHEMA)
        schema='st03_full_'+uuid.uuid4().hex
        # Application schema installation commits once; per-statement psql
        # autocommit adds hundreds of fsyncs and does not exercise that boundary.
        self.sql('BEGIN; CREATE SCHEMA '+schema+'; SET search_path TO '+schema+',pg_catalog,pg_temp;'+scripts+scripts+'COMMIT;')
        latest = max(postgres.schema_contract()['versions'])
        self.assertEqual(self.sql('SELECT max(version) FROM '+schema+'.ingestion_schema_versions;'),str(latest))
        self.assertEqual(self.sql('SELECT count(*) FROM '+schema+'.source_observations;'),'0')
        self.assertIn(63, postgres.schema_contract()['versions'])

    def test_complete_root_slots_and_binding_commit_atomically(self):
        c=self.prepared()
        self.sql('BEGIN;'+self.content_sql(c)+self.enable()+self.bind_sql(c)+'COMMIT;')
        self.assertEqual(self.sql('SELECT payload_storage_version,payload_storage_generation FROM source_observations;'),'2|1')
        self.assertEqual(self.sql('SELECT payload FROM source_observations;'),c.template.decode())
        self.apply()
        self.assertEqual(self.sql('SELECT count(*) FROM observation_snapshots;'),'1')
        self.assertEqual(self.sql('SELECT mode,revision FROM observation_storage_control;'),'mixed|1')

    def test_incomplete_snapshot_fails_at_commit_and_rolls_back_everything(self):
        error=self.sql('BEGIN;'+self.content_sql(with_slots=False)+self.enable()+self.bind_sql()+'COMMIT;',succeeds=False)
        self.assertIn('manifest is incomplete',error)
        self.assertEqual(self.sql('SELECT count(*) FROM observation_snapshots;'),'0')
        self.assertEqual(self.sql('SELECT count(*) FROM observation_text_blobs;'),'0')
        self.assertEqual(self.sql('SELECT id,run_id,payload,xmin FROM source_observations ORDER BY id;'),self.original)
        self.assertEqual(self.sql('SELECT mode,revision FROM observation_storage_control;'),'inline_only|0')

    def test_dangling_snapshot_and_blob_references_are_rejected(self):
        error=self.sql("INSERT INTO observation_storage_pins(snapshot_id,owner_kind,owner_id) VALUES('"+'c'*64+"','migration','fixture');",False)
        self.assertIn('foreign key',error)
        c=self.prepared();bad=replace(c.slots[0],blob_sha256='c'*64)
        error=self.sql('BEGIN;'+self.content_sql(c,False)+self.slot_sql(c,bad)+'COMMIT;',False)
        self.assertIn('foreign key',error)

    def test_duplicate_ordinals_and_mismatched_template_slots_are_rejected(self):
        c=self.prepared()
        error=self.sql('BEGIN;'+self.content_sql(c)+self.slot_sql(c,c.slots[0])+'COMMIT;',False)
        self.assertIn('duplicate key',error)
        for changed in (replace(c.slots[0],byte_offset=0),replace(c.slots[0],json_pointer='/documents/0/url')):
            with self.subTest(slot=changed):
                error=self.sql('BEGIN;'+self.content_sql(c,False)+self.slot_sql(c,changed)+'COMMIT;',False)
                self.assertIn('slots do not match',error)

    def test_slot_set_cannot_be_appended_after_snapshot_commit(self):
        c=self.prepared();self.sql('BEGIN;'+self.content_sql(c)+'COMMIT;')
        self.assertIn('new snapshot',self.sql(self.slot_sql(c,c.slots[0]),False))

    def test_content_bodies_policies_and_slots_are_immutable(self):
        self.sql('BEGIN;'+self.content_sql()+'COMMIT;')
        for table,column in (('observation_text_blobs','literal'),('observation_snapshots','template'),
                             ('observation_storage_policies','descriptor'),('observation_snapshot_strings','json_pointer')):
            with self.subTest(table=table):
                self.assertIn('immutable',self.sql('UPDATE '+table+' SET '+column+'='+column+';',False))

    def test_default_mode_missing_control_and_wrong_policy_prevent_binding(self):
        self.sql('BEGIN;'+self.content_sql()+'COMMIT;')
        self.assertIn('not enabled',self.sql(self.bind_sql(),False))
        self.sql(self.enable()+"INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES('"+
                 'c'*64+"','{}'); UPDATE observation_storage_control SET write_policy_id='"+'c'*64+"' WHERE id=1;")
        self.assertIn('write policy changed',self.sql(self.bind_sql(),False))
        self.sql('DELETE FROM observation_storage_control;')
        self.assertIn('not enabled',self.sql(self.bind_sql(),False))

    def test_binding_must_match_projection_policy_and_hashes(self):
        c=self.prepared();self.sql('BEGIN;'+self.content_sql(c)+self.enable()+'COMMIT;')
        for changed in (replace(c,template=c.template+b' '),replace(c,original_sha256='b'*64),
                        replace(c,policy_id='b'*64),replace(c,template_sha256='b'*64),replace(c,snapshot_id='c'*64)):
            with self.subTest(field=changed):
                self.assertIn('does not match',self.sql(self.bind_sql(changed),False))
        self.sql(self.bind_sql(c))
        self.assertIn('does not match',self.sql("UPDATE source_observations SET payload='{}' WHERE id=20;",False))

    def test_inline_updates_bump_generation_and_clear_stale_hash_hints(self):
        self.sql("UPDATE source_observations SET payload='{\"url\":\"https://official.invalid/new\"}',original_payload_sha256='"+'a'*64+"' WHERE id=20;")
        self.assertEqual(self.sql('SELECT payload_storage_generation,original_payload_sha256 IS NULL FROM source_observations;'),'1|t')
        self.sql('UPDATE source_observations SET payload_storage_generation=500 WHERE id=20;')
        self.assertEqual(self.sql('SELECT payload_storage_generation FROM source_observations;'),'1')
        self.assertIn('event identity',self.sql('UPDATE source_observations SET id=21 WHERE id=20;',False))

    def test_real_document_reference_guards_preserve_foreign_origins(self):
        self.sql(postgres.DOCUMENT_REFERENCE_SCHEMA+postgres.POSTGRES_DOCUMENT_REFERENCES)
        c=self.prepared();raw=json.dumps({'url':'https://official.invalid/notice','documents':[
            {'url':'https://official.invalid/a.pdf','sha256':'a'*64,'pages':[{'page':1,'text':'retained '*600}]}]})
        self.sql('UPDATE source_observations SET payload='+literal(raw)+' WHERE id=20;')
        before=self.sql('SELECT digest,observation_id,source_id,document_url FROM source_document_references;')
        self.sql('BEGIN;'+self.content_sql(c)+self.enable()+self.bind_sql(c)+'COMMIT;')
        self.assertEqual(self.sql('SELECT digest,observation_id,source_id,document_url FROM source_document_references;'),before)
        error=self.sql("INSERT INTO source_document_references VALUES('"+'a'*64+"',20,'foreign','https://official.invalid/a.pdf');",False)
        self.assertIn('does not match',error)
        self.assertIn('retained document references',self.sql("UPDATE source_runs SET source_id='foreign' WHERE id=10;",False))

    def test_required_indexes_and_deferred_complete_trigger_are_installed(self):
        names=self.sql("SELECT indexname FROM pg_indexes WHERE schemaname=current_schema() ORDER BY indexname;")
        for index in ('observation_string_blob','observation_pin_owner','observation_snapshot_binding',
                      'observation_snapshot_strings_pkey','observation_snapshots_policy_id_original_sha256_key'):
            self.assertIn(index,names)
        self.assertEqual(self.sql("SELECT tgdeferrable,tginitdeferred FROM pg_trigger WHERE tgrelid='observation_snapshots'::regclass AND tgname='observation_storage_complete';"),'t|t')
        self.assertEqual(self.sql("SELECT count(*) FROM pg_constraint WHERE conrelid='source_observations'::regclass AND conname LIKE 'observation_storage_%' AND NOT convalidated;"),'3')

    def test_application_roles_have_read_only_content_access(self):
        self.sql('GRANT USAGE ON SCHEMA '+self.schema+' TO dentro_application,dentro_page_validator;')
        for role in ('dentro_application','dentro_page_validator'):
            self.assertEqual(self.sql("SELECT has_table_privilege('"+role+"','observation_text_blobs','SELECT'),has_table_privilege('"+role+"','observation_text_blobs','INSERT');"),'t|f')
            error=self.sql('SET ROLE '+role+"; UPDATE observation_storage_control SET mode='mixed';",False)
            self.assertIn('permission denied',error)

    def test_table_wide_application_update_cannot_bind_or_downgrade_referenced_content(self):
        self.sql('GRANT USAGE ON SCHEMA '+self.schema+' TO dentro_application,dentro_page_validator;'+
                 'GRANT SELECT,UPDATE ON source_observations TO dentro_application,dentro_page_validator;')
        self.sql('BEGIN;'+self.content_sql()+self.enable()+'COMMIT;')
        for role in ('dentro_application','dentro_page_validator'):
            error=self.sql('SET ROLE '+role+';'+self.bind_sql(),False)
            self.assertIn('not enabled for this writer',error)
        self.sql(self.bind_sql())
        for role in ('dentro_application','dentro_page_validator'):
            error=self.sql('SET ROLE '+role+'''; UPDATE source_observations SET payload_storage_version=1,
              payload_snapshot_id=NULL,payload_storage_policy_id=NULL,original_payload_sha256=NULL,
              payload_projection_sha256=NULL WHERE id=20;''',False)
            self.assertIn('not enabled for this writer',error)
        self.assertEqual(self.sql('SELECT payload_storage_version FROM source_observations;'),'2')

    def test_restore_metadata_does_not_require_old_transaction_identity(self):
        c=self.prepared()
        sql=self.content_sql(c).replace('template_bytes,slot_count)', 'template_bytes,slot_count,created_xid)')
        anchor=str(len(c.slots))+');INSERT INTO observation_snapshot_strings'
        sql=sql.replace(anchor,str(len(c.slots))+',1);INSERT INTO observation_snapshot_strings')
        # Logical restores load rows before trigger installation. They retain creation metadata.
        schema='st03_restore_'+uuid.uuid4().hex
        self.sql('CREATE SCHEMA '+schema+';SET search_path TO '+schema+',pg_catalog,pg_temp;'+
                 postgres.SCHEMA+'CREATE TABLE ingestion_schema_versions(version INTEGER PRIMARY KEY,description TEXT);'+
                 SCHEMA+'BEGIN;'+sql+'COMMIT;'+POSTGRES)
        self.assertEqual(self.sql('SELECT created_xid FROM '+schema+'.observation_snapshots;'),'1')

    def test_multiple_slots_require_complete_consecutive_order_without_overlaps(self):
        c=prepare_observation(json.dumps({'act_text':'x'*4094,'documents':[{'text':'y'*4094}]}).encode())
        a,b=c.slots
        cases=((a,), (replace(a,ordinal=1),replace(b,ordinal=0)),
               (a,replace(b,byte_offset=a.byte_offset+1)), (a,replace(b,ordinal=2)))
        for slots in cases:
            with self.subTest(slots=slots):
                query='BEGIN;'+self.content_sql(c,False)+''.join(self.slot_sql(c,s) for s in slots)+'COMMIT;'
                self.sql(query,False)
                self.assertEqual(self.sql('SELECT count(*) FROM observation_snapshots;'),'0')
        self.sql('BEGIN;'+self.content_sql(c)+'COMMIT;')
        self.assertEqual(self.sql('SELECT count(*) FROM observation_snapshot_strings;'),'2')

    def test_captured_search_path_ignores_a_shadow_runtime_namespace(self):
        c=self.prepared()
        self.sql('BEGIN;'+self.content_sql(c)+self.enable()+'COMMIT;')
        shadow='st03_shadow_'+uuid.uuid4().hex
        query='CREATE SCHEMA '+shadow+'; SET search_path TO '+shadow+',pg_catalog,pg_temp;'
        query+='CREATE TABLE observation_snapshots(snapshot_id TEXT);'
        query+=self.bind_sql(c).replace('UPDATE source_observations','UPDATE '+self.schema+'.source_observations')
        self.sql(query)
        self.assertEqual(self.sql('SELECT payload_storage_version FROM source_observations;'),'2')


if __name__=='__main__':
    unittest.main()
