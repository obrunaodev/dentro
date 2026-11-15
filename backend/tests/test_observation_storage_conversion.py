"""Verify real PostgreSQL conversion, atomic recovery and independent evidence identities."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_observation_reads as reads
import test_observation_commit_fences as fences
from app import postgres
from app.job_queue import JobQueue
from app.observation_content import StorageCodecError, storage_policy
from app.observation_storage import StorageContention, load_observation
from app.observation_storage_conversion import (
    commit_conversion, conversion_status, prepare_conversion, start_conversion,
)
from app.observation_storage_migration import create_plan


class ObservationStorageConversionTest(unittest.TestCase):
    payload = reads.ObservationReadsTest.payload
    add = reads.ObservationReadsTest.add

    def setUp(self):
        reads.ObservationReadsTest.setUp(self)
        self.repo = postgres.PostgresRepository(self.repo.database_url)
        self.policy = storage_policy()[0]

    def rows(self, table):
        with self.repo.connection() as db:
            return [dict(r) for r in db.execute('SELECT * FROM '+table)]

    def start(self, **limits):
        self.plan = create_plan(self.repo, 'conversion-copy', 'original-source-receipt', **limits)
        start_conversion(self.repo, self.plan['migration_id'], 'conversion-copy', 'original-source-receipt', self.policy)

    def prepare(self, cursor=0):
        return prepare_conversion(self.repo, self.plan['migration_id'], 'conversion-copy',
                                  'original-source-receipt', self.policy, cursor)

    def status(self):
        return conversion_status(self.repo, self.plan['migration_id'], 'conversion-copy', 'original-source-receipt', self.policy)

    def raw(self, identity, source='official'):
        with self.repo.connection() as db:
            return load_observation(db, identity, source).raw

    def protected(self):
        return {name: self.rows(name) for name in ('source_runs', 'source_document_references', 'source_document_versions',
            'users', 'sessions', 'documents', 'saved', 'worker_jobs', 'source_offsets', 'opportunities',
            'opportunity_versions', 'page_validation_candidates', 'page_validation_decisions',
            'page_validation_selections', 'observation_storage_control', 'observation_storage_migrations',
            'observation_storage_migration_items')}

    def test_two_origins_share_blobs_without_changing_bytes_references_or_jobs(self):
        body = self.payload(); body['label'] = 'ação / \\ literal'
        raw = json.dumps(body, ensure_ascii=True, indent=2) + '\n'
        first, run1 = self.add(raw=raw)
        second, run2 = self.add(raw=raw, source='independent')
        user = self.repo.create_user('retained', 'fixture-password')
        queue = JobQueue(self.repo); queue.enqueue('fixture', 'held', {'source_id': 'official'}); queue.claim(['fixture'])
        with self.repo.connection() as db:
            db.execute("INSERT INTO opportunities VALUES('saved','{}','review')")
            db.execute("INSERT INTO saved VALUES(?,'saved')", (user,))
            db.execute("INSERT INTO documents(id,user_id,title,path) VALUES('private',?,'Untouched','not-read')", (user,))
            db.execute("UPDATE observation_storage_control SET mode='normalized_required',revision=revision+1")
        self.start(); before = self.protected()
        turn = self.prepare(); result = commit_conversion(self.repo, turn)
        self.assertEqual([r['outcome'] for r in result['outcomes']], ['converted', 'converted'])
        self.assertEqual(self.protected(), before)
        self.assertEqual([(r['id'], r['run_id']) for r in self.rows('source_observations')], [(first, run1), (second, run2)])
        self.assertEqual(len(self.rows('source_document_references')), 2)
        self.assertEqual(len(self.rows('observation_text_blobs')), 1)
        self.assertEqual(len(self.rows('observation_snapshots')), 1)
        self.assertEqual(len(self.rows('observation_storage_pins')), 1)
        for identity, source in ((first, 'official'), (second, 'independent')):
            restored = self.raw(identity, source)
            self.assertEqual(restored, raw.encode())
            receipt = next(r for r in self.rows('observation_storage_conversion_items') if r['observation_id'] == identity)
            self.assertEqual(json.loads(receipt['receipt'])['original_sha256'], hashlib.sha256(restored).hexdigest())
            self.assertEqual(json.loads(receipt['receipt'])['original_bytes'], len(restored))
        snapshot = self.rows('observation_storage_conversion_items'), self.rows('observation_storage_conversion_turns')
        self.assertEqual(commit_conversion(self.repo, turn), result)
        self.assertEqual((self.rows('observation_storage_conversion_items'), self.rows('observation_storage_conversion_turns')), snapshot)
        self.assertTrue(self.status()['conversion_complete'])
        self.assertFalse(self.status()['migration_complete'])

    def test_noops_unresolved_and_fixed_ceiling_remain_distinct(self):
        small, _ = self.add(payload={'url': 'https://publisher.invalid/small'})
        referenced, _ = self.add(normalized=True)
        unsupported, _ = self.add(raw='{"x":1,"x":2}')
        self.start(row_limit=1); later, _ = self.add()
        old = {r['id']: r for r in self.rows('source_observations')}
        cursor, outcomes = 0, []
        for _ in range(3):
            result = commit_conversion(self.repo, self.prepare(cursor)); cursor = result['cursor']
            outcomes.extend(r['outcome'] for r in result['outcomes'])
        self.assertEqual(outcomes, ['unchanged_small', 'already_converted', 'unresolved'])
        self.assertEqual({r['id']: r for r in self.rows('source_observations')}, old)
        self.assertEqual(cursor, unsupported)
        self.assertGreater(later, self.plan['ceiling'])
        self.assertEqual(self.status()['remaining'], 0)
        self.assertFalse(self.status()['conversion_complete'])
        self.assertEqual([r['id'] for r in self.status()['issues']], [unsupported])
        self.assertEqual(self.repo.observation(unsupported)['x'], 2)

    def test_crashes_at_late_row_pin_and_turn_receipt_roll_back_all_effects(self):
        first, _ = self.add(); second, _ = self.add()
        self.start(); turn = self.prepare(); original = self.rows('source_observations')
        with self.repo.connection() as db:
            db.execute('CREATE TABLE st12_gate(target TEXT)'); db.execute("INSERT INTO st12_gate VALUES('off')")
            db.execute('''CREATE FUNCTION st12_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
                IF TG_TABLE_NAME=(SELECT target FROM st12_gate) THEN
                  IF TG_TABLE_NAME='source_observations' THEN
                    IF NEW.id='''+str(second)+''' THEN RAISE EXCEPTION 'ST12 injected crash'; END IF;
                  ELSE RAISE EXCEPTION 'ST12 injected crash'; END IF; END IF;
                RETURN NEW; END $$''')
            for table in ('source_observations', 'observation_storage_pins', 'observation_storage_conversion_turns'):
                action = 'UPDATE' if table == 'source_observations' else 'INSERT'
                db.execute('CREATE TRIGGER st12_fail BEFORE '+action+' ON '+table+' FOR EACH ROW EXECUTE FUNCTION st12_fail()')
        for target in ('source_observations', 'observation_storage_pins', 'observation_storage_conversion_turns'):
            with self.subTest(target=target):
                with self.repo.connection() as db: db.execute('UPDATE st12_gate SET target=?', (target,))
                with self.assertRaisesRegex(Exception, 'ST12 injected crash'): commit_conversion(self.repo, turn)
                self.assertEqual(self.rows('source_observations'), original)
                for table in ('observation_text_blobs', 'observation_snapshots', 'observation_storage_pins',
                              'observation_storage_conversion_items', 'observation_storage_conversion_turns'):
                    self.assertEqual(self.rows(table), [], table)
                self.assertEqual(self.status()['cursor'], 0)
        with self.repo.connection() as db: db.execute("UPDATE st12_gate SET target='off'")
        self.assertEqual(commit_conversion(self.repo, turn)['cursor'], second)

    def test_late_row_race_rolls_back_batch_and_reprepares_without_reusing_stale_text(self):
        first, _ = self.add(); second, _ = self.add()
        self.start(); turn = self.prepare()
        body = self.payload(label='updated')
        with self.repo.connection() as db: db.execute('UPDATE source_observations SET payload=? WHERE id=?', (json.dumps(body), second))
        result = commit_conversion(self.repo, turn)
        self.assertEqual((result['cursor'], result['outcomes'][0]['outcome']), (0, 'raced'))
        self.assertEqual(self.rows('observation_text_blobs'), [])
        self.assertTrue(all(r['payload_storage_version'] == 1 for r in self.rows('source_observations')))
        self.assertEqual(commit_conversion(self.repo, turn), result)
        commit_conversion(self.repo, self.prepare())
        self.assertEqual(json.loads(self.raw(second)), body)
        self.assertEqual(len(self.rows('observation_storage_conversion_items')), 3)

    def test_parent_source_change_loses_cas_then_preserves_the_new_origin(self):
        identity, run = self.add(payload={'act_text': 'x'*5000})
        self.start(); turn = self.prepare()
        with self.repo.connection() as db: db.execute("UPDATE source_runs SET source_id='new-origin' WHERE id=?", (run,))
        self.assertEqual(commit_conversion(self.repo, turn)['outcomes'][0]['outcome'], 'raced')
        commit_conversion(self.repo, self.prepare())
        self.assertEqual(json.loads(self.raw(identity, 'new-origin'))['act_text'], 'x'*5000)

    def test_race_attempts_survive_restarts_and_stop_after_three(self):
        identity, _ = self.add(); self.start()
        for attempt in range(3):
            turn = self.prepare()
            with self.repo.connection() as db:
                db.execute('UPDATE source_observations SET payload=? WHERE id=?', (json.dumps(self.payload(label=str(attempt))), identity))
            result = commit_conversion(self.repo, turn)
            self.assertEqual(result['outcomes'][0]['outcome'], 'raced' if attempt < 2 else 'unresolved')
            start_conversion(self.repo, self.plan['migration_id'], 'conversion-copy', 'original-source-receipt', self.policy)
        commit_conversion(self.repo, self.prepare())
        self.assertEqual(len(self.rows('observation_storage_conversion_items')), 3)
        self.assertEqual(self.status()['cursor'], identity)
        self.assertFalse(self.status()['conversion_complete'])
        self.assertEqual(self.rows('source_observations')[0]['payload_storage_version'], 1)
        self.assertEqual(self.status()['issues'][0]['retry_exhausted'], True)
        with self.assertRaisesRegex(ValueError, 'cannot be reset'):
            start_conversion(self.repo, self.plan['migration_id'], 'conversion-copy', 'original-source-receipt', self.policy, 2)

    def test_two_connections_coalesce_duplicate_turns(self):
        self.add(); self.start(); turn = self.prepare()
        def attempt():
            try: return commit_conversion(self.repo, turn)
            except StorageContention: return None
        with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(lambda _: attempt(), range(2)))
        self.assertTrue(any(r is not None for r in results))
        self.assertEqual(len(self.rows('observation_storage_conversion_turns')), 1)
        self.assertEqual(len(self.rows('observation_storage_conversion_items')), 1)
        self.assertEqual(commit_conversion(self.repo, turn), next(r for r in results if r is not None))

    def test_mode_change_blocks_prepared_conversion_without_enabling_anything(self):
        self.add(); self.start(); turn = self.prepare(); before = self.rows('source_observations')
        with self.repo.connection() as db:
            db.execute("UPDATE observation_storage_control SET mode='rollback_compatible',revision=revision+1")
        with self.assertRaises(ValueError): commit_conversion(self.repo, turn)
        with self.assertRaises(ValueError): start_conversion(self.repo, self.plan['migration_id'], 'conversion-copy', 'original-source-receipt', self.policy)
        self.assertEqual(self.rows('source_observations'), before)
        self.assertEqual(self.rows('observation_storage_conversion_items'), [])

    def test_corrupt_referenced_input_is_preserved_and_never_used_as_empty_template(self):
        identity, _ = self.add(normalized=True)
        with self.repo.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute("UPDATE observation_text_blobs SET literal=replace(literal,'x','y')")
        self.start(); before = self.rows('source_observations'), self.rows('observation_text_blobs')
        result = commit_conversion(self.repo, self.prepare())
        self.assertEqual(result['outcomes'][0]['outcome'], 'unresolved')
        self.assertEqual(result['outcomes'][0]['code'], 'storage_integrity_error')
        self.assertEqual((self.rows('source_observations'), self.rows('observation_text_blobs')), before)
        with self.assertRaises(StorageCodecError): self.repo.observation(identity)

    def test_corruption_after_preparation_rolls_back_conversion_without_repairing_shared_bytes(self):
        first, _ = self.add(); self.add(normalized=True)
        self.start(); turn = self.prepare()
        with self.repo.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute("UPDATE observation_text_blobs SET literal=replace(literal,'x','y')")
        before = self.rows('source_observations'), self.rows('observation_text_blobs')
        result = commit_conversion(self.repo, turn)
        self.assertEqual(result['outcomes'][0]['outcome'], 'unresolved')
        self.assertEqual(result['cursor'], 0)
        self.assertEqual((self.rows('source_observations'), self.rows('observation_text_blobs')), before)

    def test_cli_conversion_and_lost_response_recovery(self):
        identity, _ = self.add(); self.start()
        path = Path(__file__).resolve().parents[2] / 'tools/normalize_observations.py'
        common = [sys.executable, str(path), '--database-url', self.repo.database_url,
                  '--candidate', 'conversion-copy', '--source', 'original-source-receipt']
        identity_args = ['--migration-id', self.plan['migration_id'], '--policy', self.policy]
        for command, tail in (('convert-start', []), ('convert', ['--cursor', '0']), ('conversion-status', [])):
            result = subprocess.run([*common, command, *identity_args, *tail], text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            if command != 'convert-start': self.assertEqual(json.loads(result.stdout)['cursor'], identity)
        self.assertEqual(len(self.rows('observation_storage_conversion_items')), 1)

    def test_byte_budget_is_preserved_for_conversion_and_empty_batches_are_safe(self):
        first, _ = self.add(); second, _ = self.add()
        size = len(self.raw(first)); self.start(byte_limit=size)
        turn = self.prepare(); self.assertEqual((turn.cursor, turn.input_bytes), (first, size))
        commit_conversion(self.repo, turn)
        commit_conversion(self.repo, self.prepare(first))
        empty = self.prepare(second)
        self.assertEqual(empty.items, ())
        self.assertEqual(commit_conversion(self.repo, empty)['cursor'], second)

    def test_conversion_cannot_reapprove_rejected_evidence_or_materialize_a_catalog_entry(self):
        from app.legacy_publication_validation import opportunity_current
        fences.ObservationCommitFencesTest.setUp(self)
        item, token = fences.ObservationCommitFencesTest.evidence(self)
        self.assertTrue(self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token))
        fences.ObservationCommitFencesTest.reject(self)
        self.policy = storage_policy()[0]
        self.repo = postgres.PostgresRepository(self.repo.database_url)
        self.start(); protected = self.protected()
        commit_conversion(self.repo, self.prepare())
        self.assertEqual(self.protected(), protected)
        with self.repo.connection() as db:
            self.assertFalse(opportunity_current(db, item.id))
        self.assertEqual(self.rows('source_observations')[0]['payload_storage_version'], 2)

    def test_record_above_frozen_budget_remains_inline_without_loading_or_truncating_it(self):
        identity, _ = self.add(); original = self.raw(identity)
        self.start(byte_limit=100)
        turn = self.prepare()
        self.assertEqual(turn.input_bytes, 0)
        self.assertIsNone(turn.items[0]['prepared'])
        result = commit_conversion(self.repo, turn)
        self.assertEqual(result['outcomes'][0]['code'], 'storage_budget_exceeded')
        self.assertEqual(result['outcomes'][0]['outcome'], 'unresolved')
        self.assertEqual(self.raw(identity), original)
        self.assertEqual(self.rows('observation_snapshots'), [])
