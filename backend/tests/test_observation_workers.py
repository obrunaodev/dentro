"""Exercise mixed-format worker inputs and commit races on private PostgreSQL schemas."""
import json
import sys
import unittest
from unittest.mock import patch

import test_observation_reads as reads
import test_legacy_publication_commit as commits
import test_durable_workers as durable

from app.document_reference_backfill import (
    BackfillInputChanged, _checkpoint, _prepare_batch, _commit_batch, backfill_references,
)
from app.document_reassessment_turn import current_reference
from app.observation_content import StorageCodecError
from app.observation_inputs import observation_input, recheck_input
from app.observation_storage import prepare_storage, store_observation
from app.reassess import _candidate_batch


class ObservationWorkersTest(unittest.TestCase):
    setUp = reads.ObservationReadsTest.setUp
    payload = reads.ObservationReadsTest.payload
    add = reads.ObservationReadsTest.add

    def compact(self, observed):
        with self.repo.connection() as db:
            row = observation_input(db, observed)
        prepared = prepare_storage(row['payload'])
        with self.repo.connection() as db:
            db.execute('BEGIN')
            store_observation(db, prepared, row['run_id'], expected=row['storage_token'])

    def count(self, table):
        with self.repo.connection() as db:
            return db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]

    def test_compaction_between_worker_read_and_commit_requires_retry_without_losing_bytes(self):
        observed, _ = self.add()
        with self.repo.connection() as reader:
            original = observation_input(reader, observed, 'official')
        self.compact(observed)
        with self.assertRaises(StorageCodecError) as failure, self.repo.connection() as writer:
            writer.execute('BEGIN')
            writer.execute("INSERT INTO ingestion_migrations VALUES ('abort-prefix','0','{}',0,0)")
            recheck_input(writer, original['storage_token'], observed, 'official')
        self.assertEqual(failure.exception.code, 'storage_changed')
        self.assertEqual(self.count('ingestion_migrations'), 0)
        with self.repo.connection() as reader:
            fresh = observation_input(reader, observed, 'official')
            self.assertEqual(fresh['payload'], original['payload'])
            recheck_input(reader, fresh['storage_token'], observed, 'official')

    def test_shared_bytes_do_not_share_origin_or_parent_fences(self):
        first, run = self.add(normalized=True)
        other, _ = self.add(normalized=True, source='other')
        with self.repo.connection() as reader:
            row = observation_input(reader, first, 'official')
            self.assertIsNone(observation_input(reader, first, 'other'))
        with self.repo.connection() as writer:
            writer.execute('UPDATE source_runs SET status=? WHERE id=?', ('failed', run))
        with self.assertRaises(StorageCodecError) as failure, self.repo.connection() as reader:
            reader.execute('BEGIN')
            recheck_input(reader, row['storage_token'], first, 'official')
        self.assertEqual(failure.exception.code, 'storage_changed')
        with self.repo.connection() as reader:
            self.assertEqual(json.loads(observation_input(reader, other, 'other')['payload']), self.payload())

    def test_reference_backfill_compaction_race_preserves_checkpoint_and_retries(self):
        observed, _ = self.add()
        key = 'document-references:race'
        cursor, counts = _checkpoint(self.repo, key)
        prepared = _prepare_batch(self.repo, cursor, counts['upper_bound'], 1)
        before = self.count('source_document_references')
        self.compact(observed)
        with self.assertRaises(BackfillInputChanged):
            _commit_batch(self.repo, key, cursor, counts.copy(), prepared)
        self.assertEqual(self.count('source_document_references'), before)
        self.assertEqual(self.count('ingestion_migration_items'), 0)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT cursor FROM ingestion_migrations WHERE id=?', (key,)).fetchone()[0], str(cursor))
        result = backfill_references(self.repo, 'race', 1)
        self.assertTrue(result['all_migrated'])
        self.assertEqual((result['examined'], result['references']), (1, 1))

    def test_backfill_mixed_formats_preserves_multiple_files_urls_sources_and_ceiling(self):
        payload = self.payload()
        payload['documents'].append({**payload['documents'][0], 'url': 'https://official.invalid/second.pdf'})
        first, _ = self.add(payload)
        second, _ = self.add(payload, True, 'other')
        one = backfill_references(self.repo, 'mixed', 1)
        newer, _ = self.add(payload, True)
        two = backfill_references(self.repo, 'mixed', 1)
        self.assertEqual(one['upper_bound'], second)
        self.assertEqual(two['upper_bound'], second)
        self.assertTrue(two['all_migrated'])
        self.assertEqual((two['examined'], two['references']), (2, 4))
        with self.repo.connection() as db:
            refs = db.execute('SELECT * FROM source_document_references ORDER BY observation_id,document_url').fetchall()
            self.assertEqual(len(refs), 6)
            self.assertEqual({r['observation_id'] for r in refs}, {first, second, newer})
            self.assertEqual({r['source_id'] for r in refs if r['observation_id'] == second}, {'other'})
        self.assertTrue(backfill_references(self.repo, 'mixed', 1)['all_migrated'])

    def test_reassessment_uses_slot_availability_then_verified_original_text(self):
        inline, _ = self.add()
        referenced, _ = self.add(normalized=True)
        empty = self.payload(text='')
        empty_id, _ = self.add(empty, True)
        rows = _candidate_batch(self.repo, 0, 10)
        self.assertEqual([row['id'] for row in rows], [inline, referenced])
        self.assertNotIn(empty_id, [row['id'] for row in rows])
        self.assertTrue(all(json.loads(row['payload'])['documents'][0]['pages'][0]['text'] == 'x'*5000 for row in rows))
        self.assertTrue(all(row['storage_token'] is not None for row in rows))
        with self.repo.connection() as db:
            template = json.loads(db.execute('SELECT payload FROM source_observations WHERE id=?', (referenced,)).fetchone()[0])
        self.assertIsNone(template['documents'][0]['pages'][0]['text'])

    def test_current_reference_reconstructs_text_and_does_not_follow_replaced_url(self):
        observed, run = self.add(normalized=True)
        reference = {'observation_id': observed, 'source_id': 'official', 'digest': 'a'*64,
                     'document_url': self.payload()['documents'][0]['url']}
        row = current_reference(self.repo, reference)
        self.assertEqual(json.loads(row['payload']), self.payload())
        with self.repo.connection() as db:
            db.execute('INSERT INTO source_document_versions VALUES (?,?,?,?)',
                ('official', reference['document_url'], 'b'*64, run))
        self.assertIsNone(current_reference(self.repo, reference))

    def test_reclassification_rechecks_original_at_the_persistence_boundary(self):
        observed, _ = self.add()
        with self.repo.connection() as db:
            row = observation_input(db, observed)
        persist = self.repo._persist_source_run
        def compact_then_persist(*args, **kwargs):
            self.compact(observed)
            return persist(*args, **kwargs)
        before = self.count('source_runs')
        with patch.object(self.repo, '_persist_source_run', compact_then_persist), self.assertRaises(StorageCodecError):
            self.repo.record_source_run('official', {'status': 'partial', 'checked_at': row['checked_at'],
                'collection_mode': 'reclassification', 'reclassified_observation_id': observed,
                'observations': [json.loads(row['payload'])]}, observation_token=row['storage_token'])
        self.assertEqual(self.count('source_runs'), before)

    def test_reclassification_rechecks_origin_again_between_transactions(self):
        observed, _ = self.add()
        materialize = self.repo._materialize_source_run
        def compact_then_materialize(*args, **kwargs):
            self.compact(observed)
            return materialize(*args, **kwargs)
        with patch.object(self.repo, '_materialize_source_run', compact_then_materialize), self.assertRaises(StorageCodecError):
            self.repo.record_source_run('official', {'status': 'partial', 'checked_at': '2026-11-15T00:00:00Z',
                'collection_mode': 'reclassification', 'reclassified_observation_id': observed,
                'observations': [self.payload()]})
        self.assertEqual(self.count('opportunities'), 0)
        with self.repo.connection() as db:
            rows = db.execute('SELECT result FROM source_runs').fetchall()
        self.assertFalse(any(json.loads(row['result']).get('materialized_at') for row in rows))

    def test_publication_job_reconstructs_opening_annex_and_linked_publications(self):
        from app.assessment import automatic_id
        from app.domain import Opportunity
        from app.job_queue import JobQueue
        from app.publication_jobs import dispatch_publication_reassessment, reassess_publication
        from test_publication_logic import NoticeEvidenceTest
        payload = NoticeEvidenceTest().observation()
        foreign, foreign_run = self.add(self.payload('unrelated'), True, 'other')
        payload.update(id=foreign, run_id=foreign_run, checked_at='1900-01-01')
        for document in payload['documents']:
            document['pages'][0]['text'] += ' '*5000
        payload['assessment'] = {'version': 0}
        observed, _ = self.add(payload, True, 'legacy')
        item = Opportunity(automatic_id('legacy', payload), 'Concurso', payload['institution'],
            'federal', 'closed', 'confirmed_it', 'MG', 'statutory', 'concurso',
            payload['documents'][0]['url'], observation_id=observed,
            verification='automatic_evidence', requires_review=True)
        self.assertTrue(self.repo.put_reviewed_opportunity(item))
        linked = self.repo.opportunity_observations(item.id)
        self.assertEqual([entry['id'] for entry in linked], [observed])
        self.assertNotEqual(linked[0]['run_id'], foreign_run)
        queue = JobQueue(self.repo)
        self.assertEqual(len(dispatch_publication_reassessment(self.repo, queue)), 1)
        job = queue.claim(['publication_reassessment'])
        result = reassess_publication(self.repo, job)
        current = self.repo.opportunity(item.id)
        self.assertEqual(current['category'], 'confirmed')
        self.assertFalse(current['requires_review'])
        self.assertEqual(current['workplace'], 'MG')
        self.assertEqual(self.repo.observation(observed)['assessment']['version'], 0)
        run = self.repo.source_observations(result['reassessed_run_id'])
        self.assertTrue(run[0]['related_publications'])
        self.assertTrue(all(isinstance(page['text'], str) for publication in run[0]['related_publications']
            for document in publication['documents'] for page in document['pages']))


@unittest.skipUnless(sys.platform.startswith('linux'), 'Existing CPU supervisor acceptance requires Linux')
class NormalizedPublicationCommitTest(commits.PublicationCommitPostgresTest):
    """Repeat the existing P02 lease, permission, selection and crash contracts with format 2."""
    def prepare_case(self):
        super().prepare_case()
        # A redundant full-text field makes these small native fixtures eligible
        # for storage normalization without changing their selected page evidence.
        self.doc['text'] = '\n'.join(p['text'] for p in self.doc['pages']) * 30
        from app.observation_content import storage_policy
        policy, descriptor = storage_policy()
        with self.owner_repo.connection() as db:
            db.execute('INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES (?,?) ON CONFLICT DO NOTHING',
                (policy, json.dumps(descriptor, sort_keys=True, ensure_ascii=True, separators=(',', ':'))))
            db.execute("UPDATE observation_storage_control SET mode='mixed',revision=revision+1,write_policy_id=?", (policy,))
        persist = self.repo._persist_source_run
        def normalize_before_materialization(*args, **kwargs):
            run = persist(*args, **kwargs)
            with self.owner_repo.connection() as db:
                ids = [r[0] for r in db.execute('SELECT id FROM source_observations WHERE run_id=?', (run,))]
            for observed in ids:
                with self.owner_repo.connection() as db:
                    row = observation_input(db, observed)
                prepared = prepare_storage(row['payload'])
                with self.owner_repo.connection() as db:
                    db.execute('BEGIN')
                    store_observation(db, prepared, run, expected=row['storage_token'])
            return run
        self.repo._persist_source_run = normalize_before_materialization


class NormalizedLinkWorkerTest(unittest.TestCase):
    result = durable.DurableWorkerTest.result
    collection_job = durable.DurableWorkerTest.collection_job
    test_metadata_root_enters_authorized_shared_download_queue = durable.DurableWorkerTest.test_metadata_root_enters_authorized_shared_download_queue
    test_inspected_closed_root_does_not_expand_into_pdf_downloads = durable.DurableWorkerTest.test_inspected_closed_root_does_not_expand_into_pdf_downloads
    test_legacy_navigation_download_is_cancelled_before_network_access = durable.DurableWorkerTest.test_legacy_navigation_download_is_cancelled_before_network_access

    def setUp(self):
        durable.DurableWorkerTest.setUp(self)
        from app.observation_content import storage_policy
        policy, descriptor = storage_policy()
        with self.repo.connection() as db:
            db.execute('INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES (?,?)',
                (policy, json.dumps(descriptor, sort_keys=True, ensure_ascii=True, separators=(',', ':'))))
            db.execute("UPDATE observation_storage_control SET mode='mixed',revision=revision+1,write_policy_id=?", (policy,))
        record = self.repo.record_source_run
        def record_then_compact(source, result, *args, **kwargs):
            # Neutral fixture padding exercises a referenced publication even
            # when its HTML metadata is shorter than the normalization threshold.
            result = {**result, 'observations': [{'act_text': ' '*5000, **item} for item in result['observations']]}
            run = record(source, result, *args, **kwargs)
            with self.repo.connection() as db:
                ids = [r[0] for r in db.execute('SELECT id FROM source_observations WHERE run_id=?', (run,))]
            for observed in ids:
                with self.repo.connection() as db:
                    row = observation_input(db, observed)
                prepared = prepare_storage(row['payload'])
                with self.repo.connection() as db:
                    db.execute('BEGIN')
                    stored = store_observation(db, prepared, run, expected=row['storage_token'])
                    self.assertEqual(stored.storage_version, 2)
            return run
        self.repo.record_source_run = record_then_compact
