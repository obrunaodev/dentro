"""Recover pre-parser identities through real archived admission fixtures."""
import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_identity_repair import preview_identity_repairs, queue_identity_repair
from app.ingestion_routes import RouteChanged
from app.ingestion_merge import merge_workspaces
from app.ingestion_storage import canonical_workspace
from app.ingestion_record_context import evidence_context
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts


class RepairAssertions:
    prepare = AdmissionAssertions.prepare
    record = AdmissionAssertions.record
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job
    workspace = AdmissionAssertions.workspace

    def legacy(self, notice='1.077/2026'):
        self.prepare()
        record, = self.retain(self.record(notice=notice))
        with patch('app.ingestion_admission.notice_identifier', return_value=None):
            admit_record(self.repo, self.job(record))
        return record

    def test_preview_is_read_only_and_repair_is_idempotent(self):
        record = self.legacy()
        old = self.workspace(record)
        manifest = preview_identity_repairs(self.repo)
        candidate, = manifest['candidates']
        self.assertEqual(candidate['new_notice_id'], '1077/2026')
        self.assertEqual(self.workspace(record), old)
        first = queue_identity_repair(self.repo, candidate)
        self.assertEqual(queue_identity_repair(self.repo, candidate), first)
        job = self.queue.claim(['ingestion_admission'])
        self.assertEqual(admit_record(self.repo, job).outcome, 'admitted')
        new = self.workspace(record)
        self.assertEqual(new['id'], old['id'])
        self.assertEqual(json.loads(new['payload'])['notice_id'], '1077/2026')
        self.assertEqual(preview_identity_repairs(self.repo)['candidates'], [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_identity_aliases').fetchone()[0], 1)
        with self.assertRaises(RouteChanged):
            queue_identity_repair(self.repo, candidate)

    def test_repair_merges_into_existing_edition_and_keeps_alias(self):
        old_record = self.legacy()
        old_id = self.workspace(old_record)['id']
        with self.repo.connection() as db:
            user = db.execute("INSERT INTO users(username,password_hash) VALUES ('repair-user','test-only')").lastrowid
            db.execute("INSERT INTO opportunities VALUES (?,?,'confirmed')", (old_id, json.dumps({'id': old_id})))
            db.execute('INSERT INTO saved VALUES (?,?)', (user, old_id))
            revision = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                                  (self.source, old_record['record_key'])).fetchone()[0]
        receipt = evidence_context(self.repo, self.source, old_record['record_key'], revision)['record']['listing_evidence']

        current, = self.retain(self.record('plain', '1077/2026'))
        admit_record(self.repo, self.job(current))
        canonical = self.workspace(current)['id']
        candidate, = preview_identity_repairs(self.repo)['candidates']
        queue_identity_repair(self.repo, candidate)
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        merge = self.queue.claim(['ingestion_merge'])
        self.assertEqual(merge['payload']['alias_id'], old_id)
        self.assertEqual(merge['payload']['canonical_id'], canonical)
        merge_workspaces(self.repo, old_id, canonical, merge['payload']['proof'], merge)
        self.assertEqual(self.workspace(old_record)['id'], canonical)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT canonical_id FROM contest_workspaces WHERE id=?',
                                        (old_id,)).fetchone()[0], canonical)
        with self.repo.connection() as db:
            saved = db.execute('SELECT opportunity_id FROM saved WHERE user_id=?', (user,)).fetchone()[0]
            self.assertEqual(saved, old_id)
            self.assertEqual(canonical_workspace(db, saved), canonical)
        self.assertEqual(evidence_context(self.repo, self.source, old_record['record_key'], revision)['record']['listing_evidence'], receipt)
        self.assertEqual(preview_identity_repairs(self.repo)['candidates'], [])

    def test_ambiguous_grouped_headers_are_not_repaired(self):
        self.prepare()
        record, = self.retain(self.record(title='Concurso público — Edital 1.077/2026 e Edital 2.077/2026'))
        with patch('app.ingestion_admission.notice_identifier', return_value=None):
            admit_record(self.repo, self.job(record))
        self.assertEqual(preview_identity_repairs(self.repo)['candidates'], [])

    def test_read_only_preview_does_not_create_jobs_or_change_database(self):
        from app.ingestion_migrate import ReadOnlyRepository
        self.legacy()
        if hasattr(self.repo, 'database_url'):
            database_url = self.repo.database_url
        else:
            database_url = ''
        readonly = ReadOnlyRepository(database_url, '/tmp/unused-c10.sqlite' if database_url else self.repo.path)
        with self.repo.connection() as db:
            before = db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0]
        self.assertEqual(len(preview_identity_repairs(readonly)['candidates']), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], before)

    def test_modified_manifest_is_rejected(self):
        self.legacy()
        candidate, = preview_identity_repairs(self.repo)['candidates']
        with self.assertRaises(RouteChanged):
            queue_identity_repair(self.repo, {**candidate, 'new_notice_id': '999/2026'})

    def test_malformed_notice_remains_unresolved(self):
        self.legacy('1.07/2026')
        self.assertEqual(preview_identity_repairs(self.repo)['candidates'], [])


class RepairSqliteTest(RepairAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class RepairPostgresTest(RepairAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
