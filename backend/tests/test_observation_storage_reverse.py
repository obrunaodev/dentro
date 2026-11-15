"""Qualify scoped pinned rollback without restoring old application/user state."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_observation_storage_conversion as forward
import test_observation_commit_fences as fences
from app import postgres
from app.observation_content import storage_policy
from app.observation_reverse_schema import SCHEMA
from app.observation_storage import StorageContention, _CONTROL_KEY, _try_lock, restore_inline_observation
from app.observation_storage_conversion import commit_conversion, prepare_conversion
from app.observation_storage_reverse import (
    commit_reverse, prepare_reverse, require_rollback_capability, reverse_status, start_reverse,
)


class ObservationStorageReverseTest(unittest.TestCase):
    setUp = forward.ObservationStorageConversionTest.setUp
    payload = forward.ObservationStorageConversionTest.payload
    add = forward.ObservationStorageConversionTest.add
    rows = forward.ObservationStorageConversionTest.rows
    raw = forward.ObservationStorageConversionTest.raw

    def convert(self, **limits):
        forward.ObservationStorageConversionTest.start(self, **limits)
        cursor = 0
        for _ in range(20):
            turn = prepare_conversion(self.repo,self.plan['migration_id'],'conversion-copy','original-source-receipt',self.policy,cursor)
            if not turn.items: break
            cursor = commit_conversion(self.repo,turn)['cursor']

    def start(self, **extra):
        revision = self.rows('observation_storage_control')[0]['revision']
        return start_reverse(self.repo,self.plan['migration_id'],'conversion-copy','original-source-receipt',
                             self.policy,revision,'fixture-maintainer',{'test':'scoped-rollback'},**extra)

    def prepare(self, cursor=0):
        return prepare_reverse(self.repo,self.plan['migration_id'],'conversion-copy','original-source-receipt',self.policy,cursor)

    def status(self):
        return reverse_status(self.repo,self.plan['migration_id'],'conversion-copy','original-source-receipt',self.policy)

    def protected(self):
        return {name:self.rows(name) for name in ('source_runs','source_document_references','users','documents','saved',
            'worker_jobs','source_offsets','opportunities','opportunity_versions','page_validation_candidates',
            'page_validation_decisions','page_validation_selections','observation_storage_migrations',
            'observation_storage_migration_items','observation_storage_conversions','observation_storage_conversion_items',
            'observation_storage_conversion_turns','observation_storage_pins','observation_snapshots',
            'observation_snapshot_strings','observation_text_blobs')}

    def test_roundtrip_exact_bytes_generations_references_and_new_user_writes(self):
        body=self.payload(); body['unicode']='ação \\ /'
        raw=json.dumps(body,ensure_ascii=True,indent=2).replace('\n','\r\n')+'\r\n'
        first,run1=self.add(raw=raw); second,run2=self.add(raw=raw,source='independent')
        user=self.repo.create_user('retained','fixture-password')
        with self.repo.connection() as db:
            db.execute("INSERT INTO opportunities VALUES('new-save','{}','review')")
        self.convert(); self.start(); turn=self.prepare()
        with self.repo.connection() as db:
            db.execute("UPDATE users SET profile_text='newer profile' WHERE id=?",(user,))
            db.execute("INSERT INTO saved VALUES(?,'new-save')",(user,))
            db.execute("INSERT INTO documents(id,user_id,title,path) VALUES('new-upload',?,'New','not-read')",(user,))
        before=self.protected()
        result=commit_reverse(self.repo,turn)
        self.assertEqual([r['outcome'] for r in result['outcomes']],['restored','restored'])
        self.assertEqual(self.protected(),before)
        for identity,source,run in ((first,'official',run1),(second,'independent',run2)):
            self.assertEqual(self.raw(identity,source),raw.encode())
            row=next(r for r in self.rows('source_observations') if r['id']==identity)
            self.assertEqual((row['run_id'],row['payload_storage_version'],row['payload_storage_generation']),(run,1,2))
            self.assertIsNone(row['payload_snapshot_id'])
        receipts=self.rows('observation_storage_reverse_items')
        self.assertEqual(commit_reverse(self.repo,turn),result)
        self.assertEqual(self.rows('observation_storage_reverse_items'),receipts)
        self.assertTrue(self.status()['reverse_complete'])
        self.assertEqual(self.status()['global_referenced_rows'],0)
        self.assertFalse(self.status()['pre_storage_binary_allowed'])

    def test_newer_inline_enrichment_is_never_overwritten_by_a_stale_restore(self):
        identity,_=self.add(); self.convert(); self.start(); turn=self.prepare()
        updated=json.dumps(self.payload(label='new enrichment'))
        with self.repo.connection() as db:
            db.execute('''UPDATE source_observations SET payload=?,payload_storage_version=1,
                payload_storage_policy_id=NULL,original_payload_sha256=NULL,payload_projection_sha256=NULL,
                payload_snapshot_id=NULL WHERE id=?''',(updated,identity))
        self.assertEqual(commit_reverse(self.repo,turn)['outcomes'][0]['outcome'],'raced')
        result=commit_reverse(self.repo,self.prepare())
        self.assertEqual(result['outcomes'][0]['outcome'],'unchanged_inline')
        self.assertEqual(self.raw(identity),updated.encode())
        self.assertEqual(self.rows('source_observations')[0]['payload_storage_generation'],2)

    def test_source_change_is_preserved_and_reported_outside_original_rollback_witness(self):
        identity,run=self.add(payload={'act_text':'x'*5000})
        self.convert(); self.start(); turn=self.prepare()
        with self.repo.connection() as db: db.execute("UPDATE source_runs SET source_id='new-origin' WHERE id=?",(run,))
        self.assertEqual(commit_reverse(self.repo,turn)['outcomes'][0]['outcome'],'raced')
        result=commit_reverse(self.repo,self.prepare())
        self.assertEqual(result['outcomes'][0]['outcome'],'unresolved')
        self.assertEqual(json.loads(self.raw(identity,'new-origin'))['act_text'],'x'*5000)
        self.assertEqual(self.rows('source_observations')[0]['payload_storage_version'],2)
        self.assertFalse(self.status()['reverse_complete'])

    def test_newer_referenced_binding_is_not_adopted_even_when_its_text_can_be_read(self):
        identity,run=self.add(); self.convert()
        newer=self.payload(label='new binding'); other,_=self.add(newer,normalized=True,run=run)
        with self.repo.connection() as db:
            db.execute('''UPDATE source_observations o SET payload=t.payload,payload_storage_version=t.payload_storage_version,
                payload_storage_policy_id=t.payload_storage_policy_id,original_payload_sha256=t.original_payload_sha256,
                payload_projection_sha256=t.payload_projection_sha256,payload_snapshot_id=t.payload_snapshot_id
                FROM source_observations t WHERE o.id=? AND t.id=?''',(identity,other))
        self.start(); before=self.rows('source_observations')
        self.assertEqual(commit_reverse(self.repo,self.prepare())['outcomes'][0]['outcome'],'unresolved')
        self.assertEqual(self.rows('source_observations'),before)
        self.assertEqual(json.loads(self.raw(identity)),newer)

    def test_late_row_key_and_turn_crashes_leave_all_bindings_and_pins_unchanged(self):
        self.add(); last,_=self.add(); self.convert(); self.start(); turn=self.prepare()
        original=self.rows('source_observations'),self.protected()
        with self.repo.connection() as db:
            db.execute('CREATE TABLE st13_gate(target TEXT)'); db.execute("INSERT INTO st13_gate VALUES('off')")
            db.execute('''CREATE FUNCTION st13_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
                IF TG_TABLE_NAME=(SELECT target FROM st13_gate) THEN
                  IF TG_TABLE_NAME='source_observations' THEN
                    IF NEW.id='''+str(last)+''' THEN RAISE EXCEPTION 'ST13 crash'; END IF;
                  ELSE RAISE EXCEPTION 'ST13 crash'; END IF; END IF;
                RETURN NEW; END $$''')
            for table in ('source_observations','observation_listing_keys','observation_storage_reverse_turns'):
                action='UPDATE' if table=='source_observations' else 'INSERT'
                db.execute('CREATE TRIGGER st13_fail BEFORE '+action+' ON '+table+' FOR EACH ROW EXECUTE FUNCTION st13_fail()')
        for target in ('source_observations','observation_listing_keys','observation_storage_reverse_turns'):
            with self.subTest(target=target):
                with self.repo.connection() as db: db.execute('UPDATE st13_gate SET target=?',(target,))
                with self.assertRaisesRegex(Exception,'ST13 crash'): commit_reverse(self.repo,turn)
                self.assertEqual((self.rows('source_observations'),self.protected()),original)
                self.assertEqual(self.rows('observation_storage_reverse_items'),[])
                self.assertEqual(self.status()['cursor'],0)
        with self.repo.connection() as db: db.execute("UPDATE st13_gate SET target='off'")
        self.assertEqual(commit_reverse(self.repo,turn)['cursor'],last)

    def test_capable_readers_and_new_inline_writes_work_during_partial_rollback(self):
        first,_=self.add(); second,_=self.add(); self.convert(row_limit=1); self.start()
        commit_reverse(self.repo,self.prepare())
        self.assertEqual(self.repo.observation(first)['documents'],self.repo.observation(second)['documents'])
        added,_=self.add(normalized=True)
        self.assertEqual(next(r['payload_storage_version'] for r in self.rows('source_observations') if r['id']==added),1)
        self.assertEqual(self.status()['global_referenced_rows'],1)
        with self.assertRaisesRegex(ValueError,'Referenced observations remain'):
            require_rollback_capability(self.repo,'pre-storage')
        commit_reverse(self.repo,self.prepare(first))
        self.assertTrue(self.status()['reverse_complete'])

    def test_old_binary_selection_and_persisted_capability_downgrade_are_blocked(self):
        self.add(); self.convert()
        control=self.rows('observation_storage_control')
        with self.assertRaisesRegex(ValueError,'pre-storage binary'):
            self.start(reader_capability='pre-storage')
        self.assertEqual(self.rows('observation_storage_control'),control)
        self.assertEqual(self.rows('observation_storage_reversals'),[])
        with self.assertRaisesRegex(Exception,'inline-only downgrade is blocked'):
            with self.repo.connection() as db:
                db.execute("UPDATE observation_storage_control SET mode='inline_only',revision=revision+1")
        with self.assertRaises(Exception):
            with self.repo.connection() as db:
                db.execute("UPDATE observation_storage_control SET required_capability='pre-storage'")
        self.start(); commit_reverse(self.repo,self.prepare())
        with self.assertRaisesRegex(ValueError,'Independent rollback qualification'):
            require_rollback_capability(self.repo,'pre-storage')

    def test_producer_control_lock_prevents_a_straddled_rollback_transition(self):
        self.add(); self.convert(); old=self.rows('observation_storage_control')
        with self.repo.connection() as producer:
            _try_lock(producer,_CONTROL_KEY,shared=True)
            with self.assertRaises(StorageContention): self.start()
            with self.assertRaisesRegex(Exception,'Content writers are active'):
                with self.repo.connection() as maintenance:
                    maintenance.execute("UPDATE observation_storage_control SET mode='inline_only',revision=revision+1")
        self.assertEqual(self.rows('observation_storage_control'),old)
        self.assertEqual(self.rows('observation_storage_reversals'),[])
        self.start()

    def test_corruption_before_or_after_preparation_cannot_restore_template_or_repair_content(self):
        self.add(); self.convert(); self.start(); turn=self.prepare()
        with self.repo.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute("UPDATE observation_text_blobs SET literal=replace(literal,'x','y')")
        before=self.rows('source_observations'),self.protected()
        result=commit_reverse(self.repo,turn)
        self.assertEqual(result['outcomes'][0]['code'],'storage_integrity_error')
        self.assertEqual((self.rows('source_observations'),self.protected()),before)
        commit_reverse(self.repo,self.prepare())
        self.assertFalse(self.status()['reverse_complete'])

    def test_foreign_pin_cannot_authorize_restore_and_content_is_retained(self):
        self.add(); self.convert(); self.start(); turn=self.prepare()
        with self.repo.connection() as db:
            db.execute("UPDATE observation_storage_pins SET owner_id='another-migration'")
        before=self.rows('source_observations'),self.protected()
        result=commit_reverse(self.repo,turn)
        self.assertEqual(result['outcomes'][0]['code'],'storage_unavailable')
        self.assertEqual((self.rows('source_observations'),self.protected()),before)

    def test_concurrent_duplicate_reverse_turns_coalesce(self):
        self.add(); self.convert(); self.start(); turn=self.prepare()
        def attempt(_):
            try: return commit_reverse(self.repo,turn)
            except StorageContention: return None
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(attempt,range(2)))
        self.assertTrue(any(r is not None for r in results))
        self.assertEqual(len(self.rows('observation_storage_reverse_items')),1)
        self.assertEqual(len(self.rows('observation_storage_reverse_turns')),1)
        self.assertEqual(self.rows('source_observations')[0]['payload_storage_generation'],2)

    def test_cli_reverse_and_recover_lost_cursor_without_changing_other_state(self):
        identity,_=self.add(); self.convert()
        revision=self.rows('observation_storage_control')[0]['revision']
        path=Path(__file__).resolve().parents[2]/'tools/normalize_observations.py'
        common=[sys.executable,str(path),'--database-url',self.repo.database_url,'--candidate','conversion-copy','--source','original-source-receipt']
        identity_args=['--migration-id',self.plan['migration_id'],'--policy',self.policy]
        for command,tail in (('reverse-start',['--control-revision',str(revision),'--actor','fixture','--receipt-json','{"test":"CLI"}']),
                             ('reverse',['--cursor','0']),('reverse-status',[])):
            result=subprocess.run([*common,command,*identity_args,*tail],text=True,capture_output=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            if command!='reverse-start': self.assertEqual(json.loads(result.stdout)['cursor'],identity)
        self.assertEqual(len(self.rows('observation_storage_reverse_items')),1)

    def test_additive_schema_and_empty_reverse_do_not_approve_an_old_binary(self):
        self.convert(); self.start(); original=self.protected()
        with self.repo.connection() as db:
            db.raw.execute(SCHEMA); db.raw.execute(SCHEMA)
        self.assertEqual(self.protected(),original)
        self.assertEqual(commit_reverse(self.repo,self.prepare())['cursor'],0)
        self.assertTrue(self.status()['reverse_complete'])
        self.assertFalse(self.status()['pre_storage_binary_allowed'])

    def test_corrupt_pinned_input_is_rejected_before_any_restore_is_prepared(self):
        self.add(); self.convert(); self.start()
        with self.repo.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute("UPDATE observation_text_blobs SET literal=replace(literal,'x','y')")
        turn=self.prepare()
        self.assertIsNone(turn.items[0]['prepared'])
        self.assertEqual(turn.items[0]['receipt']['code'],'storage_integrity_error')
        old=self.rows('source_observations'),self.protected()
        commit_reverse(self.repo,turn)
        self.assertEqual((self.rows('source_observations'),self.protected()),old)

    def test_reverse_race_budget_survives_restart_without_reset_or_infinite_retry(self):
        identity,run=self.add(); self.convert(); self.start()
        for attempt in range(3):
            with self.repo.connection() as db: db.execute("UPDATE source_runs SET status='partial' WHERE id=?",(run,))
            turn=self.prepare()
            with self.repo.connection() as db: db.execute("UPDATE source_runs SET status='failed' WHERE id=?",(run,))
            result=commit_reverse(self.repo,turn)
            self.assertEqual(result['outcomes'][0]['outcome'],'raced' if attempt<2 else 'unresolved')
            self.start()
        with self.repo.connection() as db: db.execute("UPDATE source_runs SET status='partial' WHERE id=?",(run,))
        commit_reverse(self.repo,self.prepare())
        self.assertEqual(len(self.rows('observation_storage_reverse_items')),3)
        self.assertEqual(self.status()['cursor'],identity)
        self.assertFalse(self.status()['reverse_complete'])
        self.assertTrue(self.status()['issues'][0]['retry_exhausted'])
        self.assertEqual(self.rows('source_observations')[0]['payload_storage_version'],2)
        with self.assertRaisesRegex(ValueError,'cannot be reset'): self.start(max_attempts=2)

    def test_low_level_restore_does_not_relax_a_shorter_caller_lock_budget(self):
        self.add(); self.convert(); self.start(); turn=self.prepare()
        with self.repo.connection() as db:
            db.execute('''CREATE FUNCTION st13_timeout_guard() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
                IF current_setting('lock_timeout')<>'5ms' THEN RAISE EXCEPTION 'Rollback relaxed the lock budget'; END IF;
                RETURN NEW; END $$''')
            db.execute('CREATE TRIGGER st13_timeout_guard BEFORE UPDATE ON source_observations FOR EACH ROW EXECUTE FUNCTION st13_timeout_guard()')
        item=turn.items[0]
        with self.repo.connection() as db:
            db.execute("SET LOCAL lock_timeout='5ms'")
            restore_inline_observation(db,item['prepared'],item['token'],self.plan['migration_id'])
            self.assertEqual(db.execute("SELECT current_setting('lock_timeout')").fetchone()[0],'5ms')

    def test_reversing_to_inline_cannot_reapprove_rejected_page_evidence(self):
        from app.legacy_publication_validation import opportunity_current
        fences.ObservationCommitFencesTest.setUp(self)
        item,token=fences.ObservationCommitFencesTest.evidence(self)
        self.assertTrue(self.repo.put_reviewed_opportunity(item,automatic=True,observation_token=token))
        fences.ObservationCommitFencesTest.reject(self)
        self.policy=storage_policy()[0]
        self.repo=postgres.PostgresRepository(self.repo.database_url)
        self.convert(); self.start(); protected=self.protected()
        commit_reverse(self.repo,self.prepare())
        self.assertEqual(self.protected(),protected)
        with self.repo.connection() as db: self.assertFalse(opportunity_current(db,item.id))
        self.assertEqual(self.rows('source_observations')[0]['payload_storage_version'],1)

    def test_referenced_rows_outside_this_scope_still_block_global_downgrade(self):
        first,_=self.add(); self.convert()
        outside,_=self.add(normalized=True,source='outside-scope')
        original=self.raw(outside,'outside-scope')
        self.start(); commit_reverse(self.repo,self.prepare())
        self.assertTrue(self.status()['reverse_complete'])
        self.assertEqual(self.status()['global_referenced_rows'],1)
        self.assertEqual(self.raw(outside,'outside-scope'),original)
        self.assertGreater(outside,self.plan['ceiling'])
        self.assertEqual(self.plan['ceiling'],first)
        with self.assertRaisesRegex(Exception,'Referenced observations remain'):
            with self.repo.connection() as db:
                db.execute("UPDATE observation_storage_control SET mode='inline_only',revision=revision+1")
