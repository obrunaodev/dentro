"""Frozen duplicate previews cannot authorize retirement on their own."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app.ingestion_migration_assessment import assess_candidate
from app.ingestion_queue_manifest import create_manifest, capture_batch, assess_duplicates
import test_ingestion_contracts as contracts


class MigrationAssessmentTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'manifest.sqlite'
        self.routes = {key: {'before': {'mode': 'legacy', 'epoch': 1}, 'after': {'mode': 'paused', 'epoch': 2}}
                       for key in ('shared-resources', 'catalog-publication')}
        self.candidate = self.row('b')
        self.kept = self.row('a')
        with sqlite3.connect(self.path) as db:
            db.executescript('''CREATE TABLE metadata(snapshot_id TEXT, upper_id TEXT, source_snapshot TEXT,
                complete INTEGER, duplicates_complete INTEGER);
                INSERT INTO metadata VALUES('copy','z','historical-snapshot',1,1);
                CREATE TABLE jobs(id TEXT PRIMARY KEY, original TEXT, decision TEXT);
                CREATE TABLE duplicates(id TEXT PRIMARY KEY, retained_id TEXT, reason TEXT);''')
            db.executemany('INSERT INTO jobs VALUES (?,?,?)', [(row['id'], json.dumps(row),
                json.dumps({'classification': 'ambiguous'})) for row in (self.candidate, self.kept)])
            db.execute("INSERT INTO duplicates VALUES ('b','a','same_queued_attachment_payload')")

    def row(self, name):
        return {'id': name, 'kind': 'contest_attach', 'state': 'queued', 'lease_until': None,
                'lease_token': None, 'payload': json.dumps({'origin_key': 'o', 'resource_key': 'r',
                    'source_id': 's', '_ingestion_fence': {'routes': {'shared-resources': 1}}})}

    def assess(self, candidate=None, kept=None, routes=None, name='b'):
        return assess_candidate(self.path, 'copy', name, self.candidate if candidate is None else candidate,
                                self.kept if kept is None else kept, self.routes if routes is None else routes)

    def test_candidate_remains_non_authorizing_until_destination_proof(self):
        result = self.assess()
        self.assertEqual(result['disposition'], 'requires_destination_proof')
        self.assertFalse(result['retirement_authorized'])
        self.assertEqual((result['candidate_id'], result['representative_id']), ('b', 'a'))
        self.assertIsNone(result['destination'])
        self.assertEqual(result['source_snapshot'], 'historical-snapshot')

    def test_absent_and_incomplete_manifests_never_authorize(self):
        self.assertEqual(self.assess(name='c')['reason'], 'candidate_not_in_frozen_selection')
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE metadata SET duplicates_complete=0')
        with self.assertRaisesRegex(ValueError, 'complete manifest'):
            self.assess()
        with self.assertRaises(ValueError):
            assess_candidate(self.path, 'wrong', 'b', self.candidate, self.kept, self.routes)

    def test_changed_rows_live_lease_and_terminal_state_defer(self):
        for changed in ({**self.candidate, 'payload': '{}'}, {**self.candidate, 'state': 'succeeded'},
                        {**self.candidate, 'state': 'running', 'lease_until': 100}):
            result = self.assess(candidate=changed)
            self.assertEqual(result['reason'], 'current_rows_changed')
            self.assertFalse(result['retirement_authorized'])
        self.assertEqual(self.assess(kept={**self.kept, 'state': 'cancelled'})['reason'], 'current_rows_changed')

    def test_saved_queued_row_with_a_lease_still_defers(self):
        leased = {**self.candidate, 'lease_token': 'token', 'lease_until': 999}
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE jobs SET original=? WHERE id=\'b\'', (json.dumps(leased),))
        self.assertEqual(self.assess(candidate=leased)['reason'], 'lease_requires_review')

    def test_hash_collision_or_changed_source_or_fence_defers(self):
        for payload in ({'origin_key':'o', 'resource_key':'other'},
                        {'origin_key':'o', 'resource_key':'r', 'source_id':'other'},
                        {'origin_key':'o', 'resource_key':'r', '_ingestion_fence':{'routes':{'shared-resources':2}}}):
            with sqlite3.connect(self.path) as db:
                db.execute('UPDATE jobs SET original=? WHERE id=\'a\'',
                           (json.dumps({**self.kept, 'payload':json.dumps(payload)}),))
            self.assertEqual(self.assess()['reason'], 'payload_mismatch')

    def test_representative_cannot_also_be_retired(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO duplicates VALUES('a','b','same_queued_attachment_payload')")
        self.assertEqual(self.assess()['reason'], 'representative_also_candidate')

    def test_only_verified_pause_transition_and_same_kind_can_progress(self):
        self.assertEqual(self.assess(routes={})['reason'], 'route_transition_unproven')
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE jobs SET original=? WHERE id=\'a\'',
                       (json.dumps({**self.kept, 'kind':'document_link_attach'}),))
        self.assertEqual(self.assess()['reason'], 'kind_equivalence_unproven')

    def test_malformed_and_unknown_decisions_cannot_progress(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE jobs SET decision='{}' WHERE id='a'")
        self.assertEqual(self.assess()['reason'], 'unsupported_evidence')
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE jobs SET original='not-json' WHERE id='a'")
        self.assertEqual(self.assess()['reason'], 'malformed_frozen_evidence')


class ActualManifestTest(unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository

    def test_original_c13_manifest_can_be_assessed_without_modifying_queue(self):
        with self.repo.connection() as db:
            for job_id in ('a', 'b'):
                db.execute("""INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,
                    created_at,updated_at) VALUES (?,?,'contest_attach',?,'queued',0,5,0,0)""",
                    (job_id, job_id, json.dumps({'origin_key':'origin', 'resource_key':'resource'})))
            before = {row['id']: dict(row) for row in db.execute('SELECT * FROM worker_jobs')}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'manifest.sqlite'
            create_manifest(self.repo, path, 'copy', 100)
            capture_batch(self.repo, path, 'copy')
            assess_duplicates(path, 'copy')
            routes = {key:{'before':{'mode':'legacy', 'epoch':0}, 'after':{'mode':'paused', 'epoch':1}}
                      for key in ('shared-resources', 'catalog-publication')}
            result = assess_candidate(path, 'copy', 'b', before['b'], before['a'], routes)
            self.assertEqual(result['disposition'], 'requires_destination_proof')
            self.assertFalse(result['retirement_authorized'])
        with self.repo.connection() as db:
            self.assertEqual(before, {row['id']: dict(row) for row in db.execute('SELECT * FROM worker_jobs')})


if __name__ == '__main__':
    unittest.main()
