"""Exercise legacy recovery, durable limits and shared bytes through actual workers."""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ingestion_container_refresh import dispatch_container_refreshes
from app.ingestion_linked_act_preview import _require_preview, request_linked_act_preview
from app.ingestion_record_context import evidence_context, record_context
from app.ingestion_recovery_budget import reserve_recovery
from app.ingestion_storage import encode, transaction
from app.job_queue import LeaseLost
from app.worker import process_job
from test_ingestion_linked_act_preview import LinkedActPreviewTest
import test_ingestion_contracts as contracts


class RecoveryAssertions:
    def current(self, target):
        return evidence_context(self.repo, target['source_id'], target['record_key'], target['record_revision'])

    def legacy(self):
        target = self.admitted()
        context = self.current(target)
        inspection = context['inspection']
        for collection in (inspection['links'], inspection['html_content']['links']):
            for link in collection:
                link.pop('adjacent_paragraph', None)
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE job_key LIKE ?", ('linked-act:%',))
            db.execute('UPDATE ingestion_inspection_evidence SET payload=? WHERE source_id=? AND record_key=?',
                       (encode(inspection), target['source_id'], target['record_key']))
            budget = json.loads(db.execute('SELECT budget FROM discovery_records WHERE source_id=? AND record_key=?',
                                          (target['source_id'], target['record_key'])).fetchone()[0])
            budget['active_seconds'] = 120
            db.execute('UPDATE discovery_records SET budget=? WHERE source_id=? AND record_key=?',
                       (encode(budget), target['source_id'], target['record_key']))
        return target, inspection

    def test_legacy_archive_is_recovered_once_without_reset_or_network(self):
        target, original = self.legacy()
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {target['source_id']})), 1)
        self.assertEqual(dispatch_container_refreshes(self.repo, {target['source_id']}), [])
        job = self.queue.claim(['ingestion_inspection_cpu'])
        with patch('collectors.deadline_fetch.fetch', side_effect=AssertionError('archive recovery must not fetch')):
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'relationships_recovered')
        recovered = self.current(target)['inspection']
        self.assertEqual(recovered['lead_pdf'], original['lead_pdf'])
        self.assertTrue(any('adjacent_paragraph' in link and 'homolog' in link['title'].lower()
                            for link in recovered['links']))
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {target['source_id']})), 1)
        self.assertEqual(dispatch_container_refreshes(self.repo, {target['source_id']}), [])
        while (job := self.queue.claim(['ingestion_container'])) is not None:
            self.assertIn(process_job(self.repo, self.queue, job, self.snapshot), ('container_complete', 'container_continued'))
        with self.repo.connection() as db:
            row = db.execute('SELECT original_budget,seconds FROM ingestion_recovery_allowances').fetchone()
            self.assertEqual(json.loads(row['original_budget'])['active_seconds'], 120)
            self.assertEqual(row['seconds'], 10)
            spent = db.execute('SELECT budget FROM discovery_records WHERE source_id=? AND record_key=?',
                               (target['source_id'], target['record_key'])).fetchone()[0]
            self.assertEqual(json.loads(spent)['active_seconds'], 120)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ?", ('relationship-recovery:%',)).fetchone()[0], 1)
        preview = self.queue.claim(['ingestion_inspection'])
        self.assertIsNotNone(preview)
        self.assertIn('linked_act', preview['payload'])

    def test_recovery_allowance_remains_spent_and_rejects_stale_workers(self):
        target = self.admitted()
        context = self.current(target)
        job = self.queue.claim(['ingestion_inspection'])
        with self.repo.connection() as db:
            before = db.execute('SELECT budget FROM discovery_records WHERE source_id=? AND record_key=?',
                                (target['source_id'], target['record_key'])).fetchone()[0]
        self.assertTrue(reserve_recovery(self.repo, job, context, seconds=120, fetches=2))
        self.assertFalse(reserve_recovery(self.repo, job, context, seconds=1))
        self.assertFalse(reserve_recovery(self.repo, job, context, fetches=1))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT budget FROM discovery_records WHERE source_id=? AND record_key=?',
                                       (target['source_id'], target['record_key'])).fetchone()[0], before)
            db.execute('UPDATE worker_jobs SET lease_token=? WHERE id=?', ('replacement', job['id']))
        with self.assertRaises(LeaseLost):
            reserve_recovery(self.repo, job, context, seconds=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT seconds,fetches FROM ingestion_recovery_allowances').fetchone()['seconds'], 120)

    def test_publisher_cooldown_does_not_spend_a_recovery_fetch(self):
        import time
        from urllib.parse import urlsplit
        target = self.admitted()
        host = urlsplit(target['linked_act']['proof']['url']).hostname
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_http_hosts(host,blocked_until) VALUES (?,?) ON CONFLICT(host) DO UPDATE SET blocked_until=excluded.blocked_until',
                       (host, time.time() + 120))
        job = self.queue.claim(['ingestion_inspection'])
        with patch('app.ingestion_linked_act_preview.fetch', side_effect=AssertionError('publisher is cooling down')):
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'waiting_publisher')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_recovery_allowances').fetchone()[0], 0)
            self.assertIsNone(db.execute('SELECT owner FROM ingestion_preview_fetches').fetchone()[0])

    def test_exhausted_recovery_does_not_loop_or_replace_existing_evidence(self):
        target, original = self.legacy()
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {target['source_id']})), 1)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertTrue(reserve_recovery(self.repo, job, self.current(target), seconds=120))
        self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'relationship_recovery_budget_exhausted')
        self.assertEqual(self.current(target)['inspection'], original)
        self.assertEqual(dispatch_container_refreshes(self.repo, {target['source_id']}), [])
        self.assertIsNone(self.queue.claim(['ingestion_inspection_cpu']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT seconds FROM ingestion_recovery_allowances').fetchone()[0], 120)

    def test_previous_policy_budget_failure_gets_only_one_new_attempt(self):
        from app.ingestion_linked_act_preview import wake_uninspected_linked_acts
        from app.ingestion_storage import identity
        target = self.admitted()
        preview = target['linked_act']
        legacy_key = 'linked-act:' + identity({'workspace': preview['workspace_id'], 'scan': preview['scan_id'],
            'ordinal': preview['ordinal'], 'fence': target['_ingestion_fence'], 'proof': preview['proof']})
        context = self.current(target)
        with transaction(self.repo) as db:
            db.execute("UPDATE worker_jobs SET job_key=?,state='succeeded',last_error=? WHERE job_key LIKE ?",
                       (legacy_key, 'inspection_budget_exhausted', 'linked-act:%'))
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (preview['workspace_id'],)).fetchone()[0])
            for _ in range(34):
                wake_uninspected_linked_acts(db, self.repo, context, workspace, preview['scan_id'], target['_ingestion_fence'])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ? AND state='queued'", ('linked-act:%',)).fetchone()[0], 1)
        job = self.queue.claim(['ingestion_inspection'])
        self.assertIsNotNone(job)
        self.queue.finish(job, 'bounded recovery failed')
        with transaction(self.repo) as db:
            wake_uninspected_linked_acts(db, self.repo, context, workspace, preview['scan_id'], target['_ingestion_fence'])
            self.assertEqual(db.execute('SELECT attempts FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ?', ('linked-act:%',)).fetchone()[0], 2)

    def test_stale_recovery_worker_cannot_rewrite_archived_evidence(self):
        target, original = self.legacy()
        dispatch_container_refreshes(self.repo, {target['source_id']})
        job = self.queue.claim(['ingestion_inspection_cpu'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_token=? WHERE id=?', ('replacement', job['id']))
        self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'lease_lost')
        self.assertEqual(self.current(target)['inspection'], original)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_recovery_allowances').fetchone()[0], 0)

    def test_restored_archive_gets_one_bounded_recovery_episode(self):
        from collectors.archive import read_public_archive
        target, original = self.legacy()
        dispatch_container_refreshes(self.repo, {target['source_id']})
        path, body = read_public_archive(original['archive_key'], original['sha256'], 5 * 1024 * 1024)
        path.write_bytes(b'corrupted archive')
        for _ in range(2):
            job = self.queue.claim(['ingestion_inspection_cpu'])
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'retry')
            with self.repo.connection() as db:
                db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0], 'dead')
        self.assertEqual(dispatch_container_refreshes(self.repo, {target['source_id']}), [])
        path.write_bytes(body)
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {target['source_id']})), 1)
        self.assertEqual(dispatch_container_refreshes(self.repo, {target['source_id']}), [])
        recovery = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(recovery['payload']['archive_restoration_of'], job['id'])
        self.assertEqual(process_job(self.repo, self.queue, recovery, self.snapshot), 'relationships_recovered')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT attempts FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT seconds FROM ingestion_recovery_allowances').fetchone()[0], 10)

    def second_observation(self, target):
        preview = target['linked_act']
        scan = preview['scan_id'] + '-second'
        context = self.current(target)
        with transaction(self.repo) as db:
            row = dict(db.execute('SELECT * FROM ingestion_container_scans WHERE id=?', (preview['scan_id'],)).fetchone())
            row['id'] = scan
            columns = list(row)
            db.execute('INSERT INTO ingestion_container_scans(' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                       tuple(row[key] for key in columns))
            marker = db.execute('SELECT fingerprint,generation FROM ingestion_container_contexts WHERE scan_id=?', (preview['scan_id'],)).fetchone()
            db.execute('INSERT INTO ingestion_container_contexts(scan_id,fingerprint,generation,prepared) VALUES (?,?,?,1)',
                       (scan, marker['fingerprint'], marker['generation'] + 1))
            link = dict(db.execute('SELECT * FROM ingestion_container_links WHERE scan_id=? AND ordinal=?',
                                   (preview['scan_id'], preview['ordinal'])).fetchone())
            link['scan_id'] = scan
            columns = list(link)
            db.execute('INSERT INTO ingestion_container_links(' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                       tuple(link[key] for key in columns))
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (preview['workspace_id'],)).fetchone()[0])
            request_linked_act_preview(db, self.repo, context, workspace, scan, preview['ordinal'], preview['proof']['link'], target['_ingestion_fence'])

    def test_parallel_observations_share_fetch_lease_and_stale_owner_cannot_publish(self):
        from app.ingestion_preview_cache import claim_preview, publish_preview
        target = self.admitted()
        self.second_observation(target)
        first = self.queue.claim(['ingestion_inspection'])
        second = self.queue.claim(['ingestion_inspection'])
        context = record_context(self.repo, first)
        acquired = claim_preview(self.repo, first, context, _require_preview)
        self.assertEqual(acquired['state'], 'fetch')
        self.assertEqual(claim_preview(self.repo, second, record_context(self.repo, second), _require_preview)['state'], 'waiting')
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_preview_fetches SET owner=? WHERE resource_key=?', ('replacement', acquired['resource_key']))
        with transaction(self.repo) as db:
            with self.assertRaises(LeaseLost):
                publish_preview(db, first, acquired['resource_key'], {'sha256': 'a' * 64})
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT document FROM ingestion_preview_fetches').fetchone()[0])

    def test_concurrent_recovery_reservations_cannot_exceed_the_allowance(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        target = self.admitted()
        self.second_observation(target)
        jobs = [self.queue.claim(['ingestion_inspection']) for _ in range(2)]
        context = self.current(target)
        barrier = Barrier(2)
        def reserve(job):
            barrier.wait(timeout=5)
            return reserve_recovery(self.repo, job, context, seconds=80)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(reserve, jobs)), [False, True])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT seconds FROM ingestion_recovery_allowances').fetchone()[0], 80)

    @unittest.skipUnless(os.environ.get('DENTRO_TEST_CEFET_ACT') and os.environ.get('DENTRO_TEST_LAYOUT_PAGES'), 'Private original PDF and layout fixtures not supplied')
    def test_two_paths_download_and_extract_once_with_one_grant_and_association(self):
        from app.ingestion_page_plan import retain_page_batch
        target = self.admitted()
        self.second_observation(target)
        data = Path(os.environ['DENTRO_TEST_CEFET_ACT']).read_bytes()
        pages = json.loads(Path(os.environ['DENTRO_TEST_LAYOUT_PAGES']).read_text())
        first = self.queue.claim(['ingestion_inspection'])
        second = self.queue.claim(['ingestion_inspection'])
        with patch('app.ingestion_linked_act_preview.fetch', return_value=data) as fetch:
            self.assertEqual(process_job(self.repo, self.queue, first, self.snapshot), 'linked_act_fetched')
            self.assertEqual(process_job(self.repo, self.queue, second, self.snapshot), 'linked_act_fetched')
            self.assertEqual(fetch.call_count, 1)
        native = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, native, self.snapshot), 'linked_act_awaiting_layout')
        with self.repo.connection() as db:
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        native = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, native, self.snapshot), 'linked_act_awaiting_layout')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
            import hashlib
            retain_page_batch(db, hashlib.sha256(data).hexdigest(), 'layout', {'total_pages': len(pages), 'pages': pages})
        for _ in range(2):
            job = self.queue.claim(['ingestion_layout'])
            self.assertIsNotNone(job)
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'linked_act_verified')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_resource_grants WHERE method='isolated_act'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM contest_resources WHERE unit_key<>'whole'").fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)

    @unittest.skipUnless(os.environ.get('DENTRO_TEST_CEFET_ACT'), 'Private original PDF not supplied')
    def test_newer_resource_bytes_invalidate_shared_preview(self):
        from app.ingestion_downloads import _archive_download
        from app.ingestion_resources import store_version
        target = self.admitted()
        self.second_observation(target)
        data = Path(os.environ['DENTRO_TEST_CEFET_ACT']).read_bytes()
        first = self.queue.claim(['ingestion_inspection'])
        second = self.queue.claim(['ingestion_inspection'])
        with patch('app.ingestion_linked_act_preview.fetch', return_value=data):
            self.assertEqual(process_job(self.repo, self.queue, first, self.snapshot), 'linked_act_fetched')
        changed = data + b'\n'
        with transaction(self.repo) as db:
            resource = db.execute('SELECT resource_key FROM ingestion_preview_fetches').fetchone()[0]
            document = _archive_download(changed, target['linked_act']['proof']['url'])
            store_version(db, resource, document)
        with patch('app.ingestion_linked_act_preview.fetch', return_value=changed) as fetch:
            self.assertEqual(process_job(self.repo, self.queue, second, self.snapshot), 'linked_act_fetched')
            self.assertEqual(fetch.call_count, 1)
        with self.repo.connection() as db:
            cached = json.loads(db.execute('SELECT document FROM ingestion_preview_fetches').fetchone()[0])
            self.assertEqual(cached['sha256'], document['sha256'])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_resource_grants WHERE method='isolated_act'").fetchone()[0], 0)

    @unittest.skipUnless(os.environ.get('DENTRO_TEST_FULL_LAYOUT'), 'Original-PDF CPU replay not requested')
    def test_exhausted_legacy_record_reaches_finalized_catalog_with_original_pdf(self):
        target, _ = self.legacy()
        dispatch_container_refreshes(self.repo, {target['source_id']})
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), self.snapshot), 'relationships_recovered')
        dispatch_container_refreshes(self.repo, {target['source_id']})
        while (job := self.queue.claim(['ingestion_container'])) is not None:
            process_job(self.repo, self.queue, job, self.snapshot)
        data = Path(os.environ['DENTRO_TEST_CEFET_ACT']).read_bytes()
        with patch('app.ingestion_linked_act_preview.fetch', return_value=data):
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection']), self.snapshot), 'linked_act_fetched')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), self.snapshot), 'linked_act_awaiting_layout')
        outcomes = []
        while (job := self.queue.claim(['ingestion_layout'])) is not None:
            outcomes.append(process_job(self.repo, self.queue, job, self.snapshot))
            self.assertLessEqual(len(outcomes), 4)
        self.assertEqual(outcomes[-1], 'linked_act_verified')
        for _ in range(20):
            job = self.queue.claim(['ingestion_reconcile', 'ingestion_facts'])
            if job is None:
                break
            process_job(self.repo, self.queue, job, self.snapshot)
        from app.ingestion_projection import dispatch_workspace_projections
        dispatch_workspace_projections(self.repo, {target['source_id']})
        while (job := self.queue.claim(['ingestion_project'])) is not None:
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
        self.main.update_region_preferences(self.main.RegionPreferences(
            scopes=['federal'], branches=['executive'], states=[{'code': 'AA', 'cities': []}]), self.request)
        self.assertEqual(self.main.discoveries(self.request)['items'], [])
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertEqual(workspace['status'], 'finalized')
            budget = db.execute('SELECT budget FROM discovery_records WHERE source_id=? AND record_key=?',
                                (target['source_id'], target['record_key'])).fetchone()[0]
            self.assertEqual(json.loads(budget)['active_seconds'], 120)
            self.assertLessEqual(db.execute('SELECT seconds FROM ingestion_recovery_allowances').fetchone()[0], 120)


class RecoverySqliteTest(RecoveryAssertions, LinkedActPreviewTest):
    pass


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class RecoveryPostgresTest(RecoveryAssertions, LinkedActPreviewTest):
    repository = contracts.IngestionPostgresTest.repository
