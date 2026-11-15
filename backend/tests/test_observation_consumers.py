"""Qualify public reads and caches with original and normalized PostgreSQL evidence."""
import asyncio
from contextlib import ExitStack
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_observation_reads as reads
import test_observation_workers as workers
import test_observation_commit_fences as commits

from app.catalog_projection import catalog_items
from app.observation_content import StorageCodecError
from app.page_validation_store import retain_policy
from app.snapshot import export_snapshot
from tools.recover_database import compact_observations, replace_observation


class ObservationConsumersTest(unittest.TestCase):
    add = reads.ObservationReadsTest.add
    evidence = commits.ObservationCommitFencesTest.evidence
    compact = workers.ObservationWorkersTest.compact
    reject = commits.ObservationCommitFencesTest.reject

    def setUp(self):
        commits.ObservationCommitFencesTest.setUp(self)
        self.folder = tempfile.TemporaryDirectory(); self.addCleanup(self.folder.cleanup)
        self.environment = patch.dict(os.environ, {'DENTRO_DATA_DIR': self.folder.name})
        self.environment.start(); self.addCleanup(self.environment.stop)

    def payload(self, label='same', text=None):
        body = reads.ObservationReadsTest.payload(self, label, text)
        body['url'] = 'https://publisher.example.org/contest'
        body['documents'][0]['url'] = body['url']+'/opening.pdf'
        body['documents'][0]['media_type'] = 'application/pdf'
        body['source_definition'] = {'url': body['url'], 'role': 'institution',
            'allowed_hosts': ['publisher.example.org'], 'path_prefix': '/contest', 'config': {}}
        return body

    def publish(self, normalized=False, label='case'):
        item, token = self.evidence(normalized, label=label)
        self.assertTrue(self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token))
        return item

    def test_public_history_and_catalog_are_identical_after_compaction(self):
        item = self.publish()
        user = self.repo.create_user('reader', 'fixture-password')
        self.repo.save(user, item.id)
        before = self.repo.public_records(), self.repo.opportunity_observations(item.id)
        urls = self.repo.followed_publication_urls('official')
        self.compact(item.observation_id)
        self.assertEqual((self.repo.public_records(), self.repo.opportunity_observations(item.id)), before)
        self.assertEqual(self.repo.followed_publication_urls('official'), urls)
        self.assertEqual(self.repo.saved(user), [item.id])
        self.assertEqual(before[1][0]['documents'][0]['pages'][0]['text'], 'x'*5000)

    def test_ordered_history_keeps_original_links_and_database_identity(self):
        item = self.publish()
        body = self.repo.observation(item.observation_id)
        later, run = self.add({**body, 'id': -1, 'run_id': -1}, False)
        with self.repo.connection() as db:
            db.execute('UPDATE source_runs SET checked_at=? WHERE id=?', ('2026-11-15T02:00:00Z', run))
        before = self.repo.opportunity_observations(item.id)
        self.assertEqual([row['id'] for row in before], [item.observation_id, later])
        self.assertEqual(before[-1]['run_id'], run)
        self.compact(item.observation_id)
        self.compact(later)
        self.assertEqual(self.repo.opportunity_observations(item.id), before)

    def test_pending_rejected_and_revoked_visibility_is_storage_independent(self):
        for state in ('pending', 'rejected', 'revoked'):
            with self.subTest(state=state):
                item = self.publish(label=state)
                if state == 'pending':
                    with self.repo.connection() as db:
                        pending = retain_policy(db, 'pending-reader', 'd'*64, 'fixture')
                        db.execute('UPDATE page_validation_requirements SET policy_id=?', (pending,))
                elif state == 'rejected':
                    self.reject()
                else:
                    with self.repo.connection() as db:
                        db.execute("UPDATE registry_sources SET authority_status='rejected' WHERE id='official'")
                before = self.repo.catalog(), self.repo.public_records(), self.repo.opportunity_observations(item.id)
                self.compact(item.observation_id)
                self.assertEqual((self.repo.catalog(), self.repo.public_records(), self.repo.opportunity_observations(item.id)), before)
                self.assertEqual(before[0], [])
                self.assertEqual(before[2][0]['documents'][0]['pages'], [])
                with self.repo.connection() as db:
                    db.execute('UPDATE page_validation_requirements SET policy_id=?', (self.policy,))
                    db.execute('UPDATE page_validation_selections SET decision_id=?,generation=1', (self.decision,))
                    db.execute("UPDATE registry_sources SET authority_status='approved' WHERE id='official'")

    def test_corrupt_snapshot_withholds_only_dependent_catalog_and_history(self):
        damaged = self.publish(True, 'damaged')
        # Different bytes isolate the healthy publication from the damaged blob.
        healthy_body = self.payload('healthy', 'Independent official text '*220)
        healthy_body['documents'][0].update(sha256='b'*64, archive_key='original/'+'b'*64)
        healthy, _ = self.add(healthy_body, True, 'other')
        manual = replace(damaged, id='independent', observation_id=healthy, verification='reviewed')
        self.repo.put_reviewed_opportunity(manual)
        with self.repo.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute("UPDATE observation_text_blobs SET literal=replace(literal,'xxx','yyy') WHERE strpos(literal,'xxx')>0")
        self.assertEqual([x['id'] for x in self.repo.public_records()], ['independent'])
        self.assertEqual(self.repo.opportunity_observations(damaged.id), [])
        self.assertTrue(self.repo.opportunity_observations('independent')[0]['documents'][0]['pages'])

    def test_corrupt_supplementary_notice_proof_does_not_break_other_catalog_items(self):
        item = self.publish()
        other = self.publish(label='independent')
        body = self.payload('supplement', 'unreadable supplement '*250)
        observed, _ = self.add(body, True)
        with self.repo.connection() as db:
            db.execute('''INSERT INTO opportunity_evidence(opportunity_id,observation_id,relationship,notice_id,notice_url)
                VALUES(?,?,?,?,?)''', (item.id, observed, 'exact_notice', '1/2026', body['documents'][0]['url']))
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute("UPDATE observation_text_blobs SET literal=replace(literal,'unreadable','xxxxxxxxxx') WHERE strpos(literal,'unreadable')>0")
        self.assertEqual([row['id'] for row in self.repo.public_records()], [other.id])
        self.assertEqual([row['id'] for row in self.repo.opportunity_observations(item.id)], [item.observation_id])

    def test_offline_migration_refuses_referenced_or_unknown_storage_before_copy(self):
        import sqlite3
        from app.migrate_sqlite import migrate
        source = Path(self.folder.name)/'offline.sqlite'
        with sqlite3.connect(source) as db:
            db.execute('CREATE TABLE source_observations(id INTEGER PRIMARY KEY,run_id INTEGER,payload TEXT,payload_storage_version INTEGER)')
            db.execute("INSERT INTO source_observations VALUES(1,1,'{}',2)")
        for version in (2, None):
            with self.subTest(version=version):
                with sqlite3.connect(source) as db:
                    db.execute('UPDATE source_observations SET payload_storage_version=?', (version,))
                with self.assertRaisesRegex(ValueError, 'storage-aware transfer'):
                    migrate(source, self.repo.database_url, self.folder.name, Path(self.folder.name)/'target')
                with self.repo.connection() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM source_observations').fetchone()[0], 0)

    def test_saved_inline_legacy_rows_import_without_a_sqlite_worker(self):
        import sqlite3
        from dataclasses import asdict
        from app.domain import Opportunity
        from app.migrate_sqlite import migrate
        source = Path(self.folder.name)/'legacy.sqlite'
        item = Opportunity('retained', 'Concurso', 'Institution', 'state', 'published', 'confirmed_it',
                           'AA', 'statutory', 'concurso', 'https://publisher.example.org/contest', observation_id=9)
        body = self.payload()
        with sqlite3.connect(source) as db:
            db.executescript('''CREATE TABLE source_runs(id INTEGER PRIMARY KEY,source_id TEXT,status TEXT,checked_at TEXT,result TEXT);
                CREATE TABLE source_observations(id INTEGER PRIMARY KEY,run_id INTEGER,payload TEXT);
                CREATE TABLE users(id INTEGER PRIMARY KEY,username TEXT,password_hash TEXT,role TEXT,profile_text TEXT);
                CREATE TABLE opportunities(id TEXT PRIMARY KEY,payload TEXT,category TEXT);
                CREATE TABLE saved(user_id INTEGER,opportunity_id TEXT);''')
            db.execute("INSERT INTO source_runs VALUES(7,'official','partial','2026-11-15','{}')")
            db.execute('INSERT INTO source_observations VALUES(9,7,?)', (json.dumps(body),))
            db.execute("INSERT INTO users VALUES(5,'retained','fixture-hash','admin','private profile')")
            db.execute("INSERT INTO opportunities VALUES('retained',?,'confirmed')", (json.dumps(asdict(item)),))
            db.execute("INSERT INTO saved VALUES(5,'retained')")
        counts = migrate(source, self.repo.database_url, self.folder.name, Path(self.folder.name)/'target')
        self.assertEqual(counts['source_observations'], 1)
        self.assertEqual(self.repo.observation(9)['documents'], body['documents'])
        self.assertEqual(self.repo.saved(5), ['retained'])
        self.assertEqual(self.repo.get_profile(5), 'private profile')

    def test_notice_reconciliation_uses_reconstructed_opening_text(self):
        from test_notice_reconciliation import NoticeReconciliationTest, opening_document
        from app.notice_reconciliation import reconcile_exact_notices
        documents = [opening_document('https://publisher.example.org/'+name+'.pdf') for name in ('first', 'second')]
        for document in documents:
            document['pages'][0]['text'] += ' '*5000
        observed = [NoticeReconciliationTest.seed(self, name, document)
                    for name, document in zip(('first', 'second'), documents)]
        for identity in observed:
            self.compact(identity)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT MIN(payload_storage_version) FROM source_observations').fetchone()[0], 2)
        result = reconcile_exact_notices(self.repo)
        self.assertEqual([(row['alias_id'], row['canonical_id']) for row in result['aliased']], [('second', 'first')])
        self.assertEqual({row['id'] for row in self.repo.opportunity_observations('first')}, set(observed))

    def test_prepared_catalog_cannot_resurrect_rejected_evidence(self):
        item = self.publish(True)
        public = self.repo.public_records()[0]
        with self.repo.connection() as db:
            db.execute('INSERT INTO catalog_records VALUES (?,1,?,0)', (item.id, json.dumps(public)))
        self.reject()
        with patch.dict(os.environ, {'DENTRO_INCREMENTAL_CATALOG': '1'}):
            self.assertEqual(catalog_items(self.repo), [])

    def test_shared_bytes_cannot_restore_text_for_an_unapproved_origin(self):
        from app.pdf_refresh import refresh_pdf_text
        item = self.publish(True)
        body = {key: value for key, value in self.repo.observation(item.observation_id).items() if key not in ('id', 'run_id')}
        observed, _ = self.add(body, True, 'unapproved')
        foreign = replace(item, id='foreign', observation_id=observed, verification='reviewed')
        self.assertTrue(self.repo.put_reviewed_opportunity(foreign))
        document = self.repo.opportunity_observations('foreign')[0]['documents'][0]
        self.assertEqual(document['url'], body['documents'][0]['url'])
        self.assertEqual(document['pages'], [])
        self.assertEqual(refresh_pdf_text(document, repo=self.repo)['pages'], [])
        self.assertTrue(self.repo.opportunity_observations(item.id)[0]['documents'][0]['pages'])

    def test_old_recovery_tools_fail_before_rewriting_referenced_observations(self):
        item = self.publish(True)
        import psycopg
        receipt = Path(self.folder.name)/'recovery.json'
        with psycopg.connect(self.repo.database_url, autocommit=True) as raw:
            before = raw.execute('SELECT payload,payload_storage_generation FROM source_observations').fetchall()
            with self.assertRaisesRegex(ValueError, 'storage-aware recovery'):
                compact_observations(raw, receipt)
            with self.assertRaisesRegex(ValueError, 'storage-aware recovery'):
                replace_observation(raw, item.observation_id+1, item.observation_id, receipt, 'https://publisher.example.org/')
            self.assertEqual(raw.execute('SELECT payload,payload_storage_generation FROM source_observations').fetchall(), before)
        self.assertFalse(receipt.exists())

    def test_reads_do_not_run_extraction_validation_or_model(self):
        item = self.publish(True)
        with ExitStack() as stack:
            for target in ('app.pdf_text.extract_pdf', 'app.layout_text.convert_pages',
                           'app.pdf_ocr.recognize_page', 'app.page_validation_cpu.main', 'agent_service.answer_question'):
                stack.enter_context(patch(target, side_effect=AssertionError('Read invoked '+target)))
            self.repo.public_records()
            self.repo.opportunity_observations(item.id)
            self.repo.catalog()
