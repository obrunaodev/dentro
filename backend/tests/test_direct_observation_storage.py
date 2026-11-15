"""Qualify direct listing/act producers against PostgreSQL normalized-required storage."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_observation_reads as reads
import test_ingestion_contracts as contracts
from test_ingestion_listing import ListingAssertions
from app.ingestion_discovery import retain_derived_record
from app.ingestion_storage import encode
from app.observation_content import storage_policy
from app.observation_storage import load_observation


def enable_required_storage(repo):
    """Enable the existing write policy only in a private PostgreSQL fixture schema."""
    policy, descriptor = storage_policy()
    with repo.connection() as db:
        db.execute('INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES (?,?) ON CONFLICT DO NOTHING',
                   (policy, json.dumps(descriptor, sort_keys=True, ensure_ascii=True, separators=(',', ':'))))
        db.execute("UPDATE observation_storage_control SET mode='normalized_required',write_policy_id=?,revision=revision+1",
                   (policy,))


class DirectObservationStorageTest(unittest.TestCase):
    def setUp(self):
        reads.ObservationReadsTest.setUp(self)
        enable_required_storage(self.repo)

    def item(self):
        text = 'Official retained content çã. '*250
        return {'record_key': 'act-one', 'record_type': 'contest_candidate',
            'title': 'Concurso público — Edital 1/2026', 'institution': 'Institution',
            'url': 'https://publisher.example.org/edition#act-1', 'excerpt': 'Concurso público',
            'unit_locator': {'raw_revision': 1}, 'act_text': text,
            'documents': [{'url': 'https://publisher.example.org/'+name+'.pdf', 'sha256': digest*64,
                'media_type': 'application/pdf', 'pages': [{'page': 1, 'text': text}]}
                for name, digest in (('opening', 'a'), ('annex', 'b'))]}

    def retain(self, item, source='official'):
        with self.repo.connection() as db:
            db.execute('BEGIN')
            run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                             (source, 'partial', '2026-11-15T00:00:00Z', '{}')).lastrowid
            revision = retain_derived_record(db, source, run, item)
        return run, revision

    def rows(self, table):
        with self.repo.connection() as db:
            return [dict(row) for row in db.execute('SELECT * FROM '+table)]

    def test_derived_origins_share_content_and_keep_two_file_references(self):
        item = self.item(); original = deepcopy(item)
        first, revision = self.retain(item)
        second, other_revision = self.retain(item, 'independent')
        repeated, repeated_revision = self.retain(item)
        self.assertEqual((revision, other_revision, repeated_revision), (1, 1, 1))
        self.assertEqual(item, original)
        self.assertEqual(self.repo.source_observations(repeated), [])
        events = self.rows('source_observations')
        self.assertEqual({row['run_id'] for row in events}, {first, second})
        self.assertTrue(all(row['payload_storage_version'] == 2 for row in events))
        self.assertEqual(len(self.rows('observation_snapshots')), 1)
        self.assertEqual(len(self.rows('observation_text_blobs')), 1)
        self.assertEqual(len(self.rows('source_document_references')), 4)
        self.assertEqual({row['source_id'] for row in self.rows('source_document_references')}, {'official', 'independent'})
        for row in self.rows('discovery_record_observations'):
            with self.repo.connection() as db:
                actual = load_observation(db, row['observation_id'], row['source_id'])
            self.assertEqual(actual.raw, encode(original).encode())

    def test_changed_edition_revision_retains_old_urls_and_document_identities(self):
        first = self.item()
        self.retain(first)
        references = self.rows('source_document_references')
        changed = deepcopy(first)
        changed['unit_locator']['raw_revision'] = 2
        changed['documents'][0]['sha256'] = 'c'*64
        changed['documents'][0]['pages'][0]['text'] += ' changed'
        run, revision = self.retain(changed)
        self.assertEqual(revision, 2)
        self.assertEqual(self.repo.source_observations(run)[0]['documents'], changed['documents'])
        self.assertEqual(len(self.rows('source_document_references')), 4)
        self.assertTrue(all(row in self.rows('source_document_references') for row in references))
        self.assertEqual(len(self.rows('observation_text_blobs')), 2)

    def test_different_government_scopes_and_organizers_use_the_same_storage_path(self):
        for scope, branch, state, organizer in (('municipal', 'executive', 'SP', 'Organizer A'),
                ('state', 'legislative', 'PE', 'Organizer B'), ('federal', 'judiciary', 'DF', 'Organizer C')):
            item = self.item()
            item['source_definition'] = {'jurisdiction': scope, 'branch': branch,
                'geography': {'state': state}, 'role': 'institution'}
            item['organizer'] = organizer
            run, _ = self.retain(item, scope)
            self.assertEqual(self.repo.source_observations(run)[0]['source_definition'], item['source_definition'])
        self.assertEqual(len(self.rows('source_observations')), 3)
        self.assertTrue(all(row['payload_storage_version'] == 2 for row in self.rows('source_observations')))
        self.assertEqual(len(self.rows('observation_text_blobs')), 1)

    def test_derived_binding_failure_rolls_back_snapshot_run_and_references(self):
        self.retain(self.item(), 'retained')
        tables = ('source_runs', 'source_observations', 'source_document_references', 'observation_snapshots',
            'observation_text_blobs', 'observation_snapshot_strings', 'discovery_records', 'discovery_record_versions',
            'discovery_record_observations', 'observation_listing_keys')
        before = {table: self.rows(table) for table in tables}
        with self.repo.connection() as db:
            db.execute("ALTER TABLE discovery_record_observations ADD CONSTRAINT st09_binding_failure CHECK(source_id<>'blocked')")
        with self.assertRaises(Exception) as caught:
            self.retain(self.item(), 'blocked')
        self.assertEqual(caught.exception.sqlstate, '23514')
        self.assertEqual({table: self.rows(table) for table in tables}, before)

    def test_reference_immutability_and_parent_identity_guards_remain_enabled(self):
        run, _ = self.retain(self.item())
        observed = self.rows('source_observations')[0]
        with self.repo.connection() as db:
            foreign = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                                 ('foreign', 'partial', '2026-11-15T00:00:00Z', '{}')).lastrowid
        template = json.loads(observed['payload'])
        template['documents'][0]['sha256'] = 'f'*64
        before = self.rows('source_observations'), self.rows('source_document_references'), self.rows('source_runs')
        mutations = [('UPDATE source_runs SET source_id=? WHERE id=?', ('foreign', run)),
            ('UPDATE source_observations SET run_id=? WHERE id=?', (foreign, observed['id'])),
            ('UPDATE source_observations SET payload=? WHERE id=?', (json.dumps(template), observed['id'])),
            ('UPDATE source_document_references SET source_id=? WHERE observation_id=?', ('foreign', observed['id']))]
        for query, values in mutations:
            with self.subTest(query=query), self.assertRaises(Exception) as caught, self.repo.connection() as db:
                db.execute(query, values)
            self.assertIn(caught.exception.sqlstate, ('P0001', '23514'))
        self.assertEqual((self.rows('source_observations'), self.rows('source_document_references'), self.rows('source_runs')), before)


class ListingObservationStorageTest(unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
    prepare = ListingAssertions.prepare
    record = ListingAssertions.record
    request = ListingAssertions.request
    claim = ListingAssertions.claim

    def setUp(self):
        contracts.IngestionContractsTest.setUp(self)
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        environment = patch.dict(os.environ, {'DENTRO_DATA_DIR': folder.name, 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'})
        environment.start(); self.addCleanup(environment.stop)
        enable_required_storage(self.repo)

    def batch(self):
        from collectors.protocols import parse_json
        from collectors.registry import validate_source
        from collectors.sources import archive_response
        raw = self.record(document_url='https://publisher.example.org/journal/opening.pdf')
        raw['act_text'] = 'Official retained content çã. '*250
        raw['documents'] = DirectObservationStorageTest.item(self)['documents']
        body = json.dumps({'items': [raw], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('storage_fixture', body, digest)
        records, _ = parse_json(body, validate_source(self.entry['definition']), self.entry['definition']['url'])
        records = [{**item, 'act_text': raw['act_text'], 'documents': raw['documents'], 'listing_evidence': {
            'url': self.entry['definition']['url'], 'sha256': digest, 'archive_key': archive}} for item in records]
        return {'status': 'success', 'checked_at': '2026-11-15T00:00:00Z', 'observations': records,
                'search_batch': {'listing_complete': True, 'next_cursor': None}}

    def test_listing_normalizes_with_atomic_candidate_handoff_and_no_text_in_jobs(self):
        from app.ingestion_listing import enumerate_listing
        self.prepare(); self.request()
        result = self.batch()
        enumerate_listing(self.repo, self.claim(), lambda *_args, **_kwargs: deepcopy(result))
        with self.repo.connection() as db:
            observed = db.execute('SELECT * FROM source_observations').fetchone()
            binding = db.execute('SELECT * FROM discovery_record_observations').fetchone()
            checkpoint = db.execute('SELECT * FROM ingestion_listing_requests').fetchone()
            jobs = db.execute("SELECT payload FROM worker_jobs WHERE kind='ingestion_admission'").fetchall()
            self.assertEqual(observed['payload_storage_version'], 2)
            self.assertEqual(binding['observation_id'], observed['id'])
            self.assertEqual((checkpoint['applied_generation'], checkpoint['state']), (1, 'idle'))
            self.assertEqual(db.execute('SELECT count(*) FROM source_document_references').fetchone()[0], 2)
            summary = db.execute('SELECT result FROM source_runs').fetchone()[0]
        text = result['observations'][0]['act_text']
        self.assertEqual(self.repo.observation(observed['id'])['act_text'], text)
        self.assertEqual(len(jobs), 1)
        self.assertNotIn(text, summary)
        self.assertTrue(all(text not in row['payload'] for row in jobs))

    def test_listing_handoff_failure_preserves_previous_state_and_rolls_back_storage(self):
        from app.ingestion_listing import enumerate_listing
        self.prepare(); self.request()
        with self.repo.connection() as db:
            db.execute("ALTER TABLE worker_jobs ADD CONSTRAINT st09_handoff_failure CHECK(kind<>'ingestion_admission')")
        result = self.batch()
        with self.assertRaises(Exception) as caught:
            enumerate_listing(self.repo, self.claim(), lambda *_args, **_kwargs: deepcopy(result))
        self.assertEqual(caught.exception.sqlstate, '23514')
        with self.repo.connection() as db:
            for table in ('source_runs', 'source_observations', 'source_document_references', 'observation_snapshots',
                          'observation_text_blobs', 'discovery_records', 'discovery_record_observations'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0], 0, table)
            self.assertEqual(db.execute('SELECT applied_generation FROM ingestion_listing_requests').fetchone()[0], 0)


class GazetteOriginStorageTest(unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository

    def setUp(self):
        contracts.IngestionContractsTest.setUp(self)
        enable_required_storage(self.repo)
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        environment = patch.dict(os.environ, {'DENTRO_DATA_DIR': folder.name, 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'})
        environment.start(); self.addCleanup(environment.stop)

    def test_real_edition_retains_separate_act_grants_and_candidate_origins(self):
        from test_ingestion_gazette import GazetteAssertions
        self.prepare = GazetteAssertions.prepare.__get__(self)
        self.act = GazetteAssertions.act.__get__(self)
        self.run_turn = GazetteAssertions.run_turn.__get__(self)
        GazetteAssertions.test_two_acts_share_bytes_but_create_separate_owned_units_and_workspaces(self)
        with self.repo.connection() as db:
            bindings = db.execute('SELECT * FROM discovery_record_observations').fetchall()
            self.assertEqual(len(bindings), 2)
            self.assertEqual(len({row['observation_id'] for row in bindings}), 2)
            for row in bindings:
                original = load_observation(db, row['observation_id'], row['source_id'])
                self.assertIn('unit_locator', json.loads(original.raw))
            self.assertEqual(db.execute('SELECT count(*) FROM observation_listing_keys').fetchone()[0], 2)
            summaries = db.execute("SELECT result FROM source_runs WHERE result::jsonb->>'collection_mode'='gazette_index'").fetchall()
            self.assertTrue(summaries)
            self.assertTrue(all('pages' not in json.loads(row['result']) for row in summaries))


class AttachmentObservationStorageTest(unittest.TestCase):
    def setUp(self):
        from test_durable_workers import DurableWorkerTest
        DurableWorkerTest.setUp(self)
        enable_required_storage(self.repo)
        environment = patch.dict(os.environ, {'DENTRO_DATA_DIR': self.directory.name,
            'DENTRO_SOURCE_ARCHIVE': self.directory.name, 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0',
            'DENTRO_PROGRESSIVE_EXTRACTION': '1', 'DENTRO_CONTEST_FIRST': '0'})
        environment.start(); self.addCleanup(environment.stop)

    def test_download_attachment_and_reclassification_retry_share_verified_storage(self):
        from app.collection import configured_targets
        from app.document_links import collect_document_link, attach_document_link
        from test_durable_workers import DurableWorkerTest
        source = configured_targets(self.repo, self.owner)[0]
        url = 'https://publisher.example.org/concurso/1'
        observation = {'url': url, 'title': 'Concurso público 01/2026', 'source_definition': source,
            'discovery_cursor': {'pending': [url]}, 'admission': {'action': 'inspect', 'reason': 'metadata_incomplete'}}
        self.repo.record_source_run(source['id'], {**DurableWorkerTest.result(self, source['id']),
            'metadata_only': True, 'observations': [observation]}, expected_checkpoint=self.repo.source_checkpoint(source['id']))
        fetch = self.queue.claim(['document_links'])
        body = ('<html><body>'+('Concurso publico edital com informacoes oficiais. '*200)+'</body></html>').encode()
        with patch('collectors.documents.fetch', return_value=body):
            self.assertEqual(collect_document_link(self.repo, fetch)['downloaded'], 1)
        self.queue.finish(fetch)
        attachment = self.queue.claim(['document_link_attach'])
        result = attach_document_link(self.repo, attachment)
        stored, = self.repo.source_observations(result['run_id'])
        self.assertIsNone(stored['discovery_cursor'])
        self.assertEqual(attach_document_link(self.repo, attachment), result)
        with self.repo.connection() as db:
            row = db.execute('SELECT payload_storage_version FROM source_observations WHERE id=?', (stored['id'],)).fetchone()
            self.assertEqual(row[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM source_observations').fetchone()[0], 2)
            reference = db.execute('SELECT * FROM source_document_references WHERE observation_id=?', (stored['id'],)).fetchone()
            self.assertEqual((reference['source_id'], reference['document_url']), (source['id'], url))
            text = stored['documents'][0]['pages'][0]['text']
            self.assertGreater(len(text), 4096)
            self.assertTrue(all(text not in row['payload'] for row in db.execute('SELECT payload FROM worker_jobs')))
            self.assertTrue(all(text not in row['result'] for row in db.execute('SELECT result FROM source_runs')))
        self.assertEqual(self.repo.discovery_cursors(source['id']), {})
        self.assertEqual(self.queue.get(attachment['job_key'])['attempts'], attachment['attempts'])
