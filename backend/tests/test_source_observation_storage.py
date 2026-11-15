"""Qualify generic source writes, shared text and atomic handoffs on PostgreSQL."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_observation_reads as reads
from app.observation_content import StorageCodecError


class SourceObservationStorageTest(unittest.TestCase):
    def setUp(self):
        reads.ObservationReadsTest.setUp(self)
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        environment = patch.dict(os.environ, {'DENTRO_DATA_DIR': folder.name,
            'DENTRO_DOWNLOAD_RESERVE_BYTES': '0', 'DENTRO_PROGRESSIVE_EXTRACTION': '0',
            'DENTRO_CONTEST_FIRST': '0', 'DENTRO_AGENT_ENABLED': '0', 'DENTRO_VISION_URL': ''})
        environment.start(); self.addCleanup(environment.stop)

    def mode(self, value):
        with self.repo.connection() as db:
            db.execute('UPDATE observation_storage_control SET mode=?,revision=revision+1 WHERE id=1', (value,))

    def observation(self):
        return {'url': 'https://publisher.example.org/contest', 'title': 'Official publication',
            'documents': [{'url': 'https://publisher.example.org/opening.pdf', 'sha256': 'a'*64,
                'media_type': 'application/pdf', 'status': 'pending',
                'pages': [{'page': 1, 'text': 'Original Portuguese text çã. '*250}]}]}

    def record(self, observation, source='official', expected_checkpoint=None, **extra):
        return self.repo.record_source_run(source, {'status': 'partial', 'checked_at': '2026-11-15T00:00:00Z',
            'observations': [observation], **extra}, expected_checkpoint=expected_checkpoint)

    def rows(self, table):
        with self.repo.connection() as db:
            return [dict(row) for row in db.execute('SELECT * FROM '+table)]

    def test_both_branches_keep_default_inline_and_mixed_event_identities(self):
        for storage in ('inline_only', 'mixed'):
            self.mode(storage)
            for progressive in ('0', '1'):
                body = self.observation(); original = deepcopy(body)
                with self.subTest(storage=storage, progressive=progressive), patch.dict(os.environ,
                        {'DENTRO_PROGRESSIVE_EXTRACTION': progressive}):
                    source = storage+'-'+progressive
                    run = self.record(body, source)
                    item, = self.repo.source_observations(run)
                    self.assertEqual(body, original)
                    self.assertEqual(item['documents'], body['documents'])
                    self.assertEqual(item['run_id'], run)
                    physical = next(row for row in self.rows('source_observations') if row['id'] == item['id'])
                    self.assertEqual(physical['payload_storage_version'], 1 if storage == 'inline_only' else 2)
                    reference, = [row for row in self.rows('source_document_references') if row['observation_id'] == item['id']]
                    self.assertEqual((reference['source_id'], reference['digest'], reference['document_url']),
                                     (source, body['documents'][0]['sha256'], body['documents'][0]['url']))
                    self.assertNotIn(body['documents'][0]['pages'][0]['text'], json.dumps(self.repo.source_run(run)))
        self.assertEqual(len(self.rows('source_runs')), 4)
        self.assertEqual(len(self.rows('source_observations')), 4)
        self.assertEqual(len(self.rows('observation_text_blobs')), 1)

    def test_repeated_checks_share_bytes_without_coalescing_history_or_sources(self):
        body = self.observation()
        runs = [self.record(body, source) for source in ('official', 'official', 'independent')]
        items = [self.repo.source_observations(run)[0] for run in runs]
        self.assertEqual(len({item['id'] for item in items}), 3)
        self.assertEqual(len(self.rows('observation_snapshots')), 1)
        self.assertEqual(len(self.rows('observation_text_blobs')), 1)
        references = self.rows('source_document_references')
        self.assertEqual(len(references), 3)
        self.assertEqual({row['source_id'] for row in references}, {'official', 'independent'})
        self.assertTrue(all(item['documents'] == body['documents'] for item in items))

    def test_two_heavy_files_and_new_bytes_at_the_same_url_preserve_all_references(self):
        body = self.observation()
        body['documents'].append({**deepcopy(body['documents'][0]),
            'url': 'https://publisher.example.org/annex.pdf', 'sha256': 'b'*64})
        first = self.record(body)
        original = self.repo.source_observations(first)[0]
        before = self.rows('source_document_references')
        self.assertEqual(len(before), 2)
        self.assertEqual({row['observation_id'] for row in before}, {original['id']})
        changed = deepcopy(body)
        changed['documents'][0]['sha256'] = 'c'*64
        changed['documents'][0]['pages'][0]['text'] += ' changed'
        second = self.record(changed)
        current = self.repo.source_observations(second)[0]
        self.assertEqual(original['documents'], body['documents'])
        self.assertEqual(current['documents'], changed['documents'])
        self.assertTrue(all(row in self.rows('source_document_references') for row in before))
        self.assertEqual(len(self.rows('source_document_references')), 4)
        self.assertEqual(len(self.rows('observation_text_blobs')), 2)
        self.assertTrue(all(row['slot_count'] == 2 for row in self.rows('observation_snapshots')))
        ledger = {row['url']: row['sha256'] for row in self.rows('source_document_versions')}
        self.assertEqual(ledger[body['documents'][0]['url']], 'c'*64)
        self.assertEqual(ledger[body['documents'][1]['url']], 'b'*64)

    def test_changed_semantic_inputs_keep_distinct_snapshots_but_share_unchanged_text(self):
        original = self.observation()
        variants = [deepcopy(original) for _ in range(6)]
        variants[1]['documents'][0]['pages'][0]['text'] += ' changed'
        variants[2]['documents'][0]['parser_version'] = 'new-parser'
        variants[3]['documents'][0]['pages'][0]['validation'] = {'accepted': False, 'policy_id': 'different'}
        variants[4]['source_authorities'] = [{'url': original['url'], 'evidence': 'Different official evidence'}]
        variants[5]['documents'][0].update(url='https://publisher.example.org/mirror.pdf', sha256='b'*64)
        runs = [self.record(body) for body in variants]
        self.assertEqual(len(self.rows('observation_snapshots')), 6)
        self.assertEqual(len(self.rows('observation_text_blobs')), 2)
        for body, run in zip(variants, runs, strict=True):
            self.assertEqual(self.repo.source_observations(run)[0]['documents'], body['documents'])

    def test_cleared_progress_and_errors_retain_events_without_copying_text(self):
        for field in ({'discovery_cursor': {'pending': ['https://publisher.example.org/next']}},
                      {'discovery_cursor': None}, {'document_errors': []},
                      {'linked_document_batch': {'next_offset': 0}}):
            for _ in range(2):
                body = {**self.observation(), **field}
                run = self.record(body)
                item, = self.repo.source_observations(run)
                for key, value in field.items():
                    self.assertEqual(item[key], value)
        self.assertEqual(len(self.rows('source_observations')), 8)
        self.assertEqual(len(self.rows('observation_text_blobs')), 1)

    def test_small_metadata_stays_inline_and_metadata_deduplication_is_unchanged(self):
        body = {'url': 'https://publisher.example.org/contest', 'title': 'Official publication'}
        first = self.record(body)
        with patch.dict(os.environ, {'DENTRO_PROGRESSIVE_EXTRACTION': '1'}):
            second = self.record({**body, 'documents': []})
        self.assertEqual(self.repo.source_run(second)['deduplicated_observations_count'], 1)
        self.assertEqual(self.repo.source_observations(second), [])
        self.assertEqual(self.rows('source_observations')[0]['payload_storage_version'], 1)
        self.assertEqual(self.rows('observation_snapshots'), [])
        self.assertEqual(self.repo.source_observations(first)[0]['title'], body['title'])

    def test_generic_typed_records_keep_discovery_bindings_in_both_branches(self):
        for progressive in ('0', '1'):
            body = {'record_type': 'unresolved', 'record_key': 'record-'+progressive,
                'url': 'https://publisher.example.org/typed/'+progressive, 'title': 'Official typed record',
                'excerpt': 'Metadata', 'act_text': 'Retained official act '*250}
            with patch.dict(os.environ, {'DENTRO_PROGRESSIVE_EXTRACTION': progressive}):
                run = self.record(body)
            item, = self.repo.source_observations(run)
            self.assertEqual(item['act_text'], body['act_text'])
            binding = next(row for row in self.rows('discovery_record_observations')
                           if row['record_key'] == body['record_key'])
            self.assertEqual(binding['observation_id'], item['id'])
            self.assertEqual(binding['source_id'], 'official')

    def test_unsupported_new_input_fails_before_writing_any_part_of_a_run(self):
        nested = 'retained'
        for _ in range(80):
            nested = {'unknown': nested}
        with self.assertRaises(StorageCodecError):
            self.record({**self.observation(), 'future_structure': nested})
        self.assertEqual(self.rows('source_runs'), [])
        self.assertEqual(self.rows('source_observations'), [])
        self.assertEqual(self.rows('observation_text_blobs'), [])

    def test_expired_worker_lease_cannot_commit_normalized_observations(self):
        from app.job_queue import JobQueue, LeaseLost
        queue = JobQueue(self.repo, lambda: 1000)
        queue.enqueue('collection', 'expired-source-check', {})
        job = queue.claim(['collection'], lease_seconds=120)
        with self.assertRaises(LeaseLost):
            self.repo.record_source_run('official', {'status': 'partial',
                'checked_at': '2026-11-15T00:00:00Z', 'observations': [self.observation()]}, job_lease=job)
        for table in ('source_runs', 'source_observations', 'source_document_references',
                      'observation_snapshots', 'observation_text_blobs'):
            self.assertEqual(self.rows(table), [], table)

    def test_classification_and_citations_are_identical_after_enabling_normalized_writes(self):
        from test_publication_logic import NoticeEvidenceTest
        body = NoticeEvidenceTest().observation()
        for document in body['documents']:
            document['pages'][0]['text'] += ' '*5000
        self.mode('inline_only')
        first = self.record(body)
        before, = self.repo.catalog()
        for progressive in ('0', '1'):
            self.mode('mixed')
            with patch.dict(os.environ, {'DENTRO_PROGRESSIVE_EXTRACTION': progressive}):
                run = self.record(body)
            after, = self.repo.catalog()
            for key in ('id', 'title', 'role_status', 'workplace', 'regime', 'evidence', 'details'):
                self.assertEqual(after[key], before[key], key)
            self.assertEqual(self.repo.source_observations(run)[0]['documents'], self.repo.source_observations(first)[0]['documents'])

    def test_failure_at_each_persistence_stage_rolls_back_all_references_and_outbox(self):
        from app.domain import Opportunity
        self.record(self.observation(), 'retained-source')
        user = self.repo.create_user('retained-user', 'fixture-password')
        saved = Opportunity('retained-contest', 'Retained', 'Institution', 'state', 'published',
                            'confirmed_it', 'AA', 'clt', 'concurso', 'https://publisher.example.org/retained')
        self.repo.put_reviewed_opportunity(saved)
        self.repo.save(user, saved.id)
        tables = ('source_runs', 'source_observations', 'source_document_references', 'source_document_versions',
                  'source_document_changes', 'source_document_retries', 'source_offsets', 'worker_jobs',
                  'collection_manifests', 'collection_resources', 'observation_text_blobs',
                  'observation_snapshots', 'observation_snapshot_strings', 'observation_listing_keys',
                  'users', 'saved', 'opportunities', 'opportunity_versions')
        targets = ('source_runs', 'observation_text_blobs', 'observation_snapshots',
                   'observation_snapshot_strings', 'source_observations', 'observation_listing_keys',
                   'source_document_references', 'worker_jobs', 'source_document_versions',
                   'source_document_changes', 'source_document_retries', 'source_offsets',
                   'collection_manifests', 'collection_resources')
        with self.repo.connection() as db:
            db.execute('CREATE TABLE st08_failure_gate(target TEXT)')
            db.execute('INSERT INTO st08_failure_gate VALUES (NULL)')
            db.execute('''CREATE FUNCTION st08_failure() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
                IF EXISTS(SELECT 1 FROM st08_failure_gate WHERE target=TG_TABLE_NAME) THEN
                    RAISE EXCEPTION 'ST08 injected failure'; END IF; RETURN NEW; END $$''')
            for table in targets:
                db.execute('CREATE TRIGGER st08_fail BEFORE INSERT OR UPDATE ON '+table+
                           ' FOR EACH ROW EXECUTE FUNCTION st08_failure()')
        before = {table: self.rows(table) for table in tables}
        body = self.observation()
        body['documents'][0]['validation_policy'] = {'fixture': 'enqueue-scan'}
        body['document_errors'] = [{'url': 'https://publisher.example.org/missing.pdf', 'error': 'HTTP 503'}]
        with patch.dict(os.environ, {'DENTRO_PROGRESSIVE_EXTRACTION': '1'}):
            for target in targets:
                with self.subTest(stage=target):
                    with self.repo.connection() as db:
                        db.execute('UPDATE st08_failure_gate SET target=?', (target,))
                    with self.assertRaisesRegex(Exception, 'ST08 injected failure'):
                        self.record(body, document_batch={'next_offset': 2},
                                    expected_checkpoint=self.repo.source_checkpoint('official'))
                    self.assertEqual({table: self.rows(table) for table in tables}, before)
            with self.repo.connection() as db:
                db.execute('UPDATE st08_failure_gate SET target=NULL')
            run = self.record(body, document_batch={'next_offset': 2},
                              expected_checkpoint=self.repo.source_checkpoint('official'))
        item, = self.repo.source_observations(run)
        self.assertEqual(self.repo.source_checkpoint('official')['offset'], 2)
        self.assertTrue(any(row['observation_id'] == item['id'] for row in self.rows('source_document_references')))
        self.assertTrue(any(row['kind'] == 'document_links_scan' and
            json.loads(row['payload'])['observation_id'] == item['id'] for row in self.rows('worker_jobs')))
        self.assertEqual(self.repo.saved(user), [saved.id])
