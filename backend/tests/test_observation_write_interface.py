"""Exercise the verified write interface through actual non-owner PostgreSQL logins."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
import uuid

import psycopg
from psycopg import sql
import test_observation_reads as reads
from app.postgres import PostgresRepository
from app.observation_storage import load_observation, prepare_storage, restore_inline_observation, store_observation, StorageCodecError
from app.observation_write import write_packet


class ObservationWriteInterfaceTest(unittest.TestCase):
    payload=reads.ObservationReadsTest.payload

    def setUp(self):
        reads.ObservationReadsTest.setUp(self)
        self.repo=PostgresRepository(self.repo.database_url)
        directory=Path(__file__).resolve().parents[2]/'deploy/sql'
        self.base_roles=(directory/'page-validation-roles.sql').read_text()
        self.write_roles=(directory/'storage-write-roles.sql').read_text()
        with self.repo.connection() as db:
            db.raw.execute(self.base_roles);db.raw.execute(self.write_roles)
            self.run=db.execute("INSERT INTO source_runs(source_id,status,checked_at,result) VALUES('official','partial','2026-11-15','{}')").lastrowid
        self.runtime=self.login('dentro_storage_runtime',application=True)
        self.migration=self.login('dentro_storage_migrator')

    def login(self,group,application=False):
        name='st14_writer_'+uuid.uuid4().hex
        with self.repo.connection() as db:
            db.raw.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS').format(sql.Identifier(name)))
            db.raw.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(group),sql.Identifier(name)))
            if application:db.raw.execute(sql.SQL('GRANT dentro_application TO {}').format(sql.Identifier(name)))
        return PostgresRepository(psycopg.conninfo.make_conninfo(self.repo.database_url,user=name))

    def save(self,repo,prepared=None,expected=None):
        if prepared is None:prepared=prepare_storage(json.dumps(self.payload(),ensure_ascii=False))
        with repo.connection() as db:
            db.execute('BEGIN')
            return store_observation(db,prepared,self.run,expected)

    def loaded(self,identity):
        with self.repo.connection() as db:return load_observation(db,identity,'official')

    def test_real_non_owner_inline_and_normalized_append(self):
        for body in ({'title':'small'},self.payload()):
            prepared=prepare_storage(json.dumps(body,ensure_ascii=False,indent=2))
            stored=self.save(self.runtime,prepared)
            self.assertEqual(self.loaded(stored.observation_id).raw,prepared.original_text.encode())
            self.assertEqual(stored.storage_version,prepared.content.storage_version)
        with self.runtime.connection() as db:
            self.assertFalse(db.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0])
            self.assertNotEqual(db.execute('SELECT session_user').fetchone()[0],'postgres')

    def test_non_owner_lossless_convert_reverse_and_pins(self):
        prepared=prepare_storage(json.dumps(self.payload(),ensure_ascii=False,indent=2))
        with self.repo.connection() as db:
            identity=db.execute('INSERT INTO source_observations(run_id,payload) VALUES(?,?) RETURNING id',(self.run,prepared.original_text)).fetchone()[0]
        first=self.loaded(identity)
        converted=self.save(self.migration,prepared,first.token)
        self.assertEqual((converted.observation_id,converted.storage_generation),(identity,1))
        with self.repo.connection() as db:
            db.execute("INSERT INTO observation_storage_pins(snapshot_id,owner_kind,owner_id) VALUES(?,'migration','fixture')",(prepared.content.snapshot_id,))
            db.execute("UPDATE observation_storage_control SET mode='rollback_compatible',revision=revision+1")
        current=self.loaded(identity)
        with self.migration.connection() as db:
            db.execute('BEGIN')
            restored=restore_inline_observation(db,prepared,current.token,'fixture')
        self.assertEqual((restored.observation_id,restored.storage_version,restored.storage_generation),(identity,1,2))
        self.assertEqual(self.loaded(identity).raw,first.raw)
        with self.repo.connection() as db:self.assertEqual(db.execute('SELECT count(*) FROM observation_storage_pins').fetchone()[0],1)

    def test_direct_and_inherited_binding_privileges_are_absent(self):
        stored=self.save(self.runtime)
        for actor in (self.runtime,self.migration):
            for statement in ("UPDATE source_observations SET payload_storage_generation=9", "UPDATE observation_text_blobs SET literal=literal",
                              "UPDATE observation_storage_control SET mode='rollback_compatible'", "SELECT observation_packet_intern('{}'::jsonb)"):
                with self.subTest(statement=statement),self.assertRaises(Exception) as caught:
                    with actor.connection() as db:db.execute(statement)
                self.assertEqual(caught.exception.sqlstate,'42501')
        with self.assertRaises(Exception):
            with self.runtime.connection() as db:db.execute("UPDATE source_observations SET payload='{}' WHERE id=?",(stored.observation_id,))
        self.assertIn('documents',json.loads(self.loaded(stored.observation_id).raw))

    def test_runtime_cannot_use_migration_rpc_or_change_validation(self):
        stored=self.save(self.runtime);current=self.loaded(stored.observation_id)
        with self.assertRaisesRegex(StorageCodecError,'migration authority'):
            self.save(self.runtime,prepare_storage(current.raw),current.token)
        with self.assertRaisesRegex(StorageCodecError,'append requires runtime authority'):
            self.save(self.migration)
        for table in ('page_validation_decisions','page_validation_selections','users'):
            with self.assertRaises(Exception) as caught:
                with self.migration.connection() as db:db.execute('SELECT * FROM '+table)
            self.assertEqual(caught.exception.sqlstate,'42501')

    def test_forged_payload_manifest_blob_and_pointer_are_rejected(self):
        prepared=prepare_storage(json.dumps(self.payload(),ensure_ascii=False))
        original=write_packet(prepared)
        changes=[]
        packet=deepcopy(original);packet['raw']=packet['raw'].replace('same','evil');changes.append(packet)
        packet=deepcopy(original);packet['template']=packet['template'].replace('same','evil');changes.append(packet)
        packet=deepcopy(original);packet['snapshot_id']='0'*64;changes.append(packet)
        packet=deepcopy(original);packet['slots'][0]['byte_offset']+=1;changes.append(packet)
        packet=deepcopy(original);packet['slots'][0]['json_pointer']='/act_text';changes.append(packet)
        packet=deepcopy(original);key=next(iter(packet['blobs']));packet['blobs'][key]=packet['blobs'][key].replace('x','y');changes.append(packet)
        packet=deepcopy(original);packet['slots']=[];packet['blobs']={};packet['template']=packet['raw'];packet['snapshot_id']=None;changes.append(packet)
        for packet in changes:
            with self.subTest(packet=list(packet)),self.assertRaises(Exception):
                with self.runtime.connection() as db:
                    db.execute('SELECT * FROM observation_storage_write(?,?::jsonb,NULL,NULL)',(self.run,json.dumps(packet)))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM source_observations').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM observation_text_blobs').fetchone()[0],0)

    def test_reprovisioning_does_not_restore_binding_table_grants(self):
        with self.repo.connection() as db:db.raw.execute(self.base_roles);db.raw.execute(self.write_roles)
        self.save(self.runtime)
        with self.assertRaises(Exception) as caught:
            with self.runtime.connection() as db:db.execute('UPDATE source_observations SET payload_snapshot_id=NULL')
        self.assertEqual(caught.exception.sqlstate,'42501')

    def test_changed_bytes_or_generation_lose_rebind_cas(self):
        prepared=prepare_storage(json.dumps(self.payload()))
        stored=self.save(self.runtime,prepared);loaded=self.loaded(stored.observation_id)
        changed=prepare_storage(json.dumps(self.payload(label='changed')))
        with self.assertRaises(ValueError):self.save(self.migration,changed,loaded.token)
        with self.repo.connection() as db:db.execute("UPDATE source_runs SET status='failed' WHERE id=?",(self.run,))
        with self.assertRaisesRegex(StorageCodecError,'storage_changed'):
            self.save(self.migration,prepared,loaded.token)

    def test_unicode_escape_offsets_and_multiple_slots_roundtrip(self):
        body=self.payload();body['unicode']='ação';body['act_text']='é\\\n'*3000
        prepared=prepare_storage(json.dumps(body,ensure_ascii=True,indent=2)+'\r\n')
        stored=self.save(self.runtime,prepared)
        self.assertEqual(self.loaded(stored.observation_id).raw,prepared.original_text.encode())

    def test_definer_is_non_login_non_superuser_and_cannot_validate(self):
        with self.repo.connection() as db:
            role=db.execute("SELECT rolsuper,rolcanlogin,rolcreaterole FROM pg_roles WHERE rolname='dentro_storage_executor'").fetchone()
            self.assertEqual(tuple(role.values()),(False,False,False))
            self.assertFalse(db.execute("SELECT has_table_privilege('dentro_storage_executor','page_validation_decisions','INSERT')").fetchone()[0])
            self.assertFalse(db.execute("SELECT has_schema_privilege('dentro_storage_executor',current_schema(),'CREATE')").fetchone()[0])
            owner=db.execute("SELECT r.rolname FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner WHERE p.oid='observation_storage_write(bigint,jsonb,jsonb,text)'::regprocedure").fetchone()[0]
            self.assertEqual(owner,'dentro_storage_executor')
        with self.assertRaises(Exception):
            with self.runtime.connection() as db:db.execute('SET LOCAL ROLE dentro_storage_executor')

    def test_missing_blob_or_null_value_is_not_a_lossless_packet(self):
        packet=write_packet(prepare_storage(json.dumps(self.payload())))
        key=next(iter(packet['blobs']))
        cases=[]
        missing=deepcopy(packet);missing['blobs']['0'*64]=missing['blobs'].pop(key);cases.append(missing)
        null=deepcopy(packet);null['blobs'][key]=None;cases.append(null)
        for body in cases:
            with self.assertRaises(Exception):
                with self.runtime.connection() as db:db.execute('SELECT * FROM observation_storage_write(?,?::jsonb,NULL,NULL)',(self.run,json.dumps(body)))

    def test_database_rebind_rejects_a_valid_alternate_snapshot(self):
        prepared=prepare_storage(json.dumps(self.payload()))
        stored=self.save(self.runtime,prepared);loaded=self.loaded(stored.observation_id)
        alternate=prepare_storage(json.dumps(self.payload(label='alternate')))
        token={key:getattr(loaded.token,key) for key in ('observation_id','run_id','source_id','checked_at','source_status','binding','original_sha256','original_bytes')}
        token['original_sha256']=alternate.content.original_sha256
        token['original_bytes']=alternate.content.original_bytes
        with self.assertRaisesRegex(Exception,'must preserve original bytes'):
            with self.migration.connection() as db:
                db.execute('SELECT * FROM observation_storage_write(?,?::jsonb,?::jsonb,NULL)',(self.run,json.dumps(write_packet(alternate)),json.dumps(token)))
        self.assertEqual(self.loaded(stored.observation_id).raw,loaded.raw)

    def test_non_owner_conversion_and_reverse_workers_commit_their_journals(self):
        from app.observation_storage_migration import create_plan
        from app.observation_storage_conversion import start_conversion,prepare_conversion,commit_conversion
        from app.observation_storage_reverse import start_reverse,prepare_reverse,commit_reverse
        prepared=prepare_storage(json.dumps(self.payload(),ensure_ascii=False,indent=2))
        with self.repo.connection() as db:
            identity=db.execute('INSERT INTO source_observations(run_id,payload) VALUES(?,?) RETURNING id',(self.run,prepared.original_text)).fetchone()[0]
        plan=create_plan(self.repo,'isolated-login','retained-source')
        start_conversion(self.repo,plan['migration_id'],'isolated-login','retained-source',plan['policy_id'])
        arguments=(plan['migration_id'],'isolated-login','retained-source',plan['policy_id'],0)
        converted=commit_conversion(self.migration,prepare_conversion(self.migration,*arguments))
        self.assertEqual(converted['outcomes'][0]['outcome'],'converted')
        with self.repo.connection() as db:revision=db.execute('SELECT revision FROM observation_storage_control WHERE id=1').fetchone()[0]
        start_reverse(self.repo,*arguments[:4],revision,'maintenance',{'test':'non-owner-worker'})
        reversed=commit_reverse(self.migration,prepare_reverse(self.migration,*arguments))
        self.assertEqual(reversed['outcomes'][0]['outcome'],'restored')
        self.assertEqual(self.loaded(identity).raw,prepared.original_text.encode())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM observation_storage_conversion_turns').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM observation_storage_reverse_turns').fetchone()[0],1)

    def test_marker_pointer_cannot_claim_another_null_location(self):
        body=self.payload();body['act_text']=None
        prepared=prepare_storage(json.dumps(body))
        packet=write_packet(prepared)
        packet['slots'][0]['json_pointer']='/act_text'
        with self.assertRaisesRegex(Exception,'pointer does not identify its byte offset'):
            with self.runtime.connection() as db:
                db.execute('SELECT * FROM observation_storage_write(?,?::jsonb,NULL,NULL)',(self.run,json.dumps(packet)))

    def test_escaped_heavy_token_cannot_hide_in_an_inline_packet(self):
        raw='{"act_text":"'+'\\u0061'*1000+'"}'
        packet={'raw':raw,'template':raw,'policy_id':prepare_storage(raw).content.policy_id,
                'snapshot_id':None,'slots':[],'blobs':{}}
        with self.assertRaisesRegex(Exception,'eligible template string was not externalized'):
            with self.runtime.connection() as db:
                db.execute('SELECT * FROM observation_storage_write(?,?::jsonb,NULL,NULL)',(self.run,json.dumps(packet)))

    def test_strict_mode_requires_the_atomic_canonical_index(self):
        prepared=prepare_storage(json.dumps(self.payload()))
        with self.repo.connection() as db:
            db.execute("UPDATE observation_storage_control SET mode='normalized_required',revision=revision+1")
        with self.assertRaisesRegex(Exception,'canonical storage evidence'):
            with self.runtime.connection() as db:
                db.execute('SELECT * FROM observation_storage_write(?,?::jsonb,NULL,NULL)',(self.run,json.dumps(write_packet(prepared))))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM source_observations').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM observation_text_blobs').fetchone()[0],0)
        stored=self.save(self.runtime,prepared)
        self.assertEqual(self.loaded(stored.observation_id).raw,prepared.original_text.encode())

    def test_caller_failure_rolls_back_content_binding_and_index_together(self):
        prepared=prepare_storage(json.dumps(self.payload()))
        with self.assertRaisesRegex(RuntimeError,'caller crash'):
            with self.runtime.connection() as db:
                db.execute('BEGIN')
                store_observation(db,prepared,self.run)
                raise RuntimeError('caller crash')
        with self.repo.connection() as db:
            for table in ('source_observations','observation_snapshots','observation_text_blobs','observation_listing_keys'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)

    def test_definer_ignores_temporary_shadow_tables(self):
        prepared=prepare_storage(json.dumps(self.payload()))
        with self.runtime.connection() as db:
            db.execute('CREATE TEMP TABLE observation_storage_control(id INTEGER,mode TEXT)')
            db.execute("INSERT INTO pg_temp.observation_storage_control VALUES(1,'inline_only')")
            result=db.execute('SELECT * FROM observation_storage_write(?,?::jsonb,NULL,NULL)',(self.run,json.dumps(write_packet(prepared)))).fetchone()
            self.assertEqual(result['storage_version'],2)
        self.assertEqual(self.loaded(result['observation_id']).raw,prepared.original_text.encode())
