"""Exercise linked act discovery and download without granting its contents."""
import hashlib
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.worker import process_job
from test_ingestion_cefet_e2e import CefetEndToEndTest


class LinkedActPreviewTest(CefetEndToEndTest):
    def admitted(self):
        outcome, _, context = self.native_pipeline()
        self.assertEqual(outcome, 'inspection_verified')
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            if job['payload']['record_key'] == context['record_key']:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'admitted')
                break
        else:
            self.fail('Expected original verified admission')
        for _ in range(40):
            job = self.queue.claim(['ingestion_container'])
            if job is None:
                break
            self.assertIn(process_job(self.repo, self.queue, job, self.snapshot), ('container_continued', 'container_complete'))
        else:
            self.fail('Expected bounded container inventory')
        with self.repo.connection() as db:
            rows = db.execute("SELECT job_key,payload FROM worker_jobs WHERE job_key LIKE ?", ('linked-act:%',)).fetchall()
        self.assertEqual(len(rows), 1)
        return json.loads(rows[0]['payload'])

    @unittest.skipUnless(os.environ.get('DENTRO_TEST_CEFET_ACT'), 'Original final-act PDF not supplied')
    def test_official_link_is_fetched_once_without_ownership(self):
        expected = self.admitted()
        data = Path(os.environ['DENTRO_TEST_CEFET_ACT']).read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), '669e3bd764087240bd72355fa3825f49a6d4925fd737f031ed29397f2ec08ad6')
        with self.repo.connection() as db:
            before = db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0]
        job = self.queue.claim(['ingestion_inspection'])
        self.assertEqual(job['payload']['linked_act'], expected['linked_act'])
        with patch('app.ingestion_linked_act_preview.fetch', return_value=data) as fetch:
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'linked_act_fetched')
        self.assertEqual(fetch.call_count, 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], before)
            result = json.loads(db.execute('SELECT payload FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0])
        self.assertEqual(result['linked_act']['phase'], 'native')
        self.assertEqual(result['linked_act']['document']['sha256'], hashlib.sha256(data).hexdigest())
        cpu = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, cpu, self.snapshot), 'linked_act_awaiting_layout')
        with self.repo.connection() as db:
            reason = db.execute('SELECT reason FROM ingestion_container_links WHERE scan_id=? AND ordinal=?',
                (job['payload']['linked_act']['scan_id'], job['payload']['linked_act']['ordinal'])).fetchone()['reason']
            pages = db.execute('SELECT validation FROM document_page_versions WHERE digest=?',
                               (hashlib.sha256(data).hexdigest(),)).fetchall()
            grants = db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0]
        self.assertEqual(reason, 'edition_relationship_unconfirmed')
        self.assertEqual(len(pages), 5)
        self.assertTrue(all(json.loads(page['validation'])['accepted'] is False for page in pages))
        self.assertEqual(grants, before)

    @unittest.skipUnless(os.environ.get('DENTRO_TEST_FULL_LAYOUT'), 'CPU layout integration not requested')
    def test_original_pdf_reaches_finalized_catalog(self):
        self.admitted()
        data = Path(os.environ['DENTRO_TEST_CEFET_ACT']).read_bytes()
        job = self.queue.claim(['ingestion_inspection'])
        with patch('app.ingestion_linked_act_preview.fetch', return_value=data):
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'linked_act_fetched')
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'linked_act_awaiting_layout')
        results = []
        source_id = job['payload']['source_id']
        while (job := self.queue.claim(['ingestion_layout'])) is not None:
            results.append(process_job(self.repo, self.queue, job, self.snapshot))
            self.assertLessEqual(len(results), 4)
        with self.repo.connection() as db:
            diagnostic = [row['reason'] for row in db.execute('SELECT reason FROM ingestion_container_links WHERE reason LIKE ?', ('linked_act_%',)).fetchall()]
        self.assertEqual(results, ['linked_act_layout_continued', 'linked_act_layout_continued', 'linked_act_verified'], str(diagnostic))
        digest = hashlib.sha256(data).hexdigest()
        with self.repo.connection() as db:
            pages = db.execute("SELECT validation FROM document_page_versions WHERE digest=? AND stage='layout'", (digest,)).fetchall()
            self.assertEqual(len(pages), 5)
            self.assertTrue(all(json.loads(page['validation'])['accepted'] for page in pages))
            grant = db.execute("SELECT resource_key,unit_key FROM ingestion_resource_grants WHERE method='isolated_act'").fetchone()
            self.assertIsNotNone(grant)
            association = db.execute('SELECT id FROM contest_resources WHERE resource_key=? AND unit_key=?',
                                     (grant['resource_key'], grant['unit_key'])).fetchone()['id']
        for _ in range(20):
            with self.repo.connection() as db:
                exists = db.execute('SELECT 1 FROM ingestion_page_facts WHERE association_id=?', (association,)).fetchone()
            if exists:
                break
            queued = self.queue.claim(['ingestion_reconcile', 'ingestion_facts'])
            self.assertIsNotNone(queued)
            process_job(self.repo, self.queue, queued, self.snapshot)
        else:
            self.fail('Verified act did not reach fact extraction')
        from app.ingestion_projection import dispatch_workspace_projections
        dispatch_workspace_projections(self.repo, {source_id})
        while (queued := self.queue.claim(['ingestion_project'])) is not None:
            self.assertEqual(process_job(self.repo, self.queue, queued, self.snapshot), 'workspace_projected')
        self.main.update_region_preferences(self.main.RegionPreferences(
            scopes=['federal'], branches=['executive'], states=[{'code': 'AA', 'cities': []}]), self.request)
        self.assertEqual(self.main.discoveries(self.request)['items'], [])
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertEqual(workspace['status'], 'finalized')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)

    @unittest.skipUnless(os.environ.get('DENTRO_TEST_LAYOUT_PAGES'), 'Original layout-page fixture not supplied')
    def test_verified_act_reaches_catalog_and_revokes_on_changed_evidence(self):
        from app.ingestion_page_plan import retain_page_batch
        from app.ingestion_projection import dispatch_workspace_projections
        from app.ingestion_permissions import require_resource_permission
        from app.ingestion_routes import RouteChanged
        self.admitted()
        data = Path(os.environ['DENTRO_TEST_CEFET_ACT']).read_bytes()
        job = self.queue.claim(['ingestion_inspection'])
        with patch('app.ingestion_linked_act_preview.fetch', return_value=data):
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'linked_act_fetched')
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'linked_act_awaiting_layout')
        digest = hashlib.sha256(data).hexdigest()
        pages = json.loads(Path(os.environ['DENTRO_TEST_LAYOUT_PAGES']).read_text())
        with self.repo.connection() as db:
            retain_page_batch(db, digest, 'layout', {'total_pages': len(pages), 'pages': pages})
        job = self.queue.claim(['ingestion_layout'])
        self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'linked_act_verified')
        with self.repo.connection() as db:
            target_id = db.execute("""SELECT c.id FROM contest_resources c JOIN ingestion_resource_grants g
                ON g.resource_key=c.resource_key AND g.unit_key=c.unit_key WHERE g.method='isolated_act'""").fetchone()['id']
        for _ in range(20):
            with self.repo.connection() as db:
                if db.execute('SELECT 1 FROM ingestion_page_facts WHERE association_id=?', (target_id,)).fetchone():
                    break
            job = self.queue.claim(['ingestion_reconcile', 'ingestion_facts'])
            if job is None:
                break
            process_job(self.repo, self.queue, job, self.snapshot)
        with self.repo.connection() as db:
            grants = db.execute("SELECT * FROM ingestion_resource_grants WHERE method='isolated_act'").fetchall()
            self.assertEqual(len(grants), 1)
            association = db.execute('SELECT * FROM contest_resources WHERE resource_key=? AND unit_key=?',
                                     (grants[0]['resource_key'], grants[0]['unit_key'])).fetchone()
            self.assertIsNotNone(association)
            target = json.loads(association['desired_input'])
            require_resource_permission(db, target)
            facts = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM ingestion_page_facts WHERE association_id=?', (association['id'],))]
            events = [event for fact in facts for event in fact['events'] if event['type'] == 'finalized']
            self.assertTrue(events)
            self.assertEqual(events[0]['published_at'], '2025-04-24')
            db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=5 AND stage='layout'", (json.dumps({'accepted': False}), digest))
            with self.assertRaises(RouteChanged):
                require_resource_permission(db, target)
            db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=5 AND stage='layout'",
                       (json.dumps(pages[4]['validation']), digest))
        dispatch_workspace_projections(self.repo, {job['payload']['source_id']})
        while (job := self.queue.claim(['ingestion_project'])) is not None:
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
        self.main.update_region_preferences(self.main.RegionPreferences(
            scopes=['federal'], branches=['executive'], states=[{'code': 'AA', 'cities': []}]), self.request)
        self.assertEqual(self.main.discoveries(self.request)['items'], [])
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertEqual(workspace['status'], 'finalized')
            require_resource_permission(db, target)
        from app.ingestion_record_context import evidence_context
        from app.ingestion_permissions import require_fetch_permission
        from app.ingestion_resources import store_version
        from app.ingestion_resource_handoffs import request_handoff
        from app.ingestion_downloads import _archive_download
        grant = dict(grants[0])
        context = evidence_context(self.repo, grant['source_id'], grant['record_key'], grant['record_revision'])
        context = {**context, 'grant_id': grant['id'], 'permission_fence': target['_ingestion_fence']}
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_recovery_allowances SET seconds=120')
            require_fetch_permission(db, context, grant['resource_key'], json.loads(grant['payload'])['url'])
            document = _archive_download(data + b'\n', json.loads(grant['payload'])['url'])
            revision = store_version(db, grant['resource_key'], document)['raw_revision']
            request_handoff(db, self.repo, grant['resource_key'], revision, target)
        while (queued := self.queue.claim(['ingestion_materialize'])) is not None:
            with patch('app.ingestion_record_context.evidence_context', side_effect=ValueError('source archive unavailable')):
                process_job(self.repo, self.queue, queued, self.snapshot)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT active FROM ingestion_resource_grants WHERE id=?', (grant['id'],)).fetchone()[0], 0)
            linked = json.loads(grant['payload'])['evidence']['linked_act']
            link = db.execute('SELECT state,reason FROM ingestion_container_links WHERE scan_id=? AND ordinal=?',
                              (linked['scan_id'], linked['ordinal'])).fetchone()
            self.assertEqual((link['state'], link['reason']), ('unresolved', 'linked_act_bytes_changed_requires_reinspection'))
            pending = db.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ? AND state='queued'", ('linked-act-revision:%',)).fetchone()[0]
            self.assertEqual(pending, 0)
        dispatch_workspace_projections(self.repo, {grant['source_id']})
        while (queued := self.queue.claim(['ingestion_project'])) is not None:
            process_job(self.repo, self.queue, queued, self.snapshot)
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertNotEqual(workspace['status'], 'finalized')
        from app.ingestion_container_refresh import dispatch_container_refreshes
        dispatch_container_refreshes(self.repo, {grant['source_id']})
        with self.repo.connection() as db:
            pending = db.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ? AND state='queued'", ('linked-act-revision:%',)).fetchone()[0]
            self.assertEqual(pending, 1)
            document = _archive_download(data + b'\n\n', json.loads(grant['payload'])['url'])
            revision = store_version(db, grant['resource_key'], document)['raw_revision']
            request_handoff(db, self.repo, grant['resource_key'], revision, target)
        while (queued := self.queue.claim(['ingestion_materialize'])) is not None:
            process_job(self.repo, self.queue, queued, self.snapshot)
        outcomes = []
        while (queued := self.queue.claim(['ingestion_inspection_cpu'])) is not None:
            outcomes.append(process_job(self.repo, self.queue, queued, self.snapshot))
        self.assertEqual(sorted(outcomes), ['linked_act_awaiting_layout', 'superseded'])
        with self.repo.connection() as db:
            retain_page_batch(db, document['sha256'], 'layout', {'total_pages': len(pages), 'pages': pages})
        queued = self.queue.claim(['ingestion_layout'])
        self.assertEqual(process_job(self.repo, self.queue, queued, self.snapshot), 'linked_act_verified')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_resource_grants WHERE method='isolated_act' AND active=1").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT seconds FROM ingestion_recovery_allowances WHERE input_key='' ").fetchone()[0], 120)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_recovery_allowances WHERE input_key<>'' ").fetchone()[0], 2)
            document = _archive_download(data, json.loads(grant['payload'])['url'])
            revision = store_version(db, grant['resource_key'], document)['raw_revision']
            request_handoff(db, self.repo, grant['resource_key'], revision, target)
        while (queued := self.queue.claim(['ingestion_materialize'])) is not None:
            process_job(self.repo, self.queue, queued, self.snapshot)
        queued = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertIsNotNone(queued)
        self.assertEqual(process_job(self.repo, self.queue, queued, self.snapshot), 'linked_act_awaiting_layout')
        queued = self.queue.claim(['ingestion_layout'])
        self.assertEqual(process_job(self.repo, self.queue, queued, self.snapshot), 'linked_act_verified')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_recovery_allowances WHERE input_key<>'' ").fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_recovery_allowances WHERE seconds=120').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_resource_grants WHERE method='isolated_act' AND active=1").fetchone()[0], 1)

    def test_stale_worker_cannot_fetch_the_linked_act(self):
        self.admitted()
        job = self.queue.claim(['ingestion_inspection'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_token=? WHERE id=?', ('another-worker', job['id']))
        with patch('app.ingestion_linked_act_preview.fetch', side_effect=AssertionError('stale fetch')):
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'lease_lost')

    def test_repeated_observation_does_not_duplicate_preview(self):
        from app.ingestion_linked_act_preview import request_linked_act_preview
        from app.ingestion_record_context import evidence_context
        target = self.admitted()
        preview = target['linked_act']
        context = evidence_context(self.repo, target['source_id'], target['record_key'], target['record_revision'])
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (preview['workspace_id'],)).fetchone()[0])
            first = request_linked_act_preview(db, self.repo, context, workspace, preview['scan_id'], preview['ordinal'], preview['proof']['link'], target['_ingestion_fence'])
            second = request_linked_act_preview(db, self.repo, context, workspace, preview['scan_id'], preview['ordinal'], preview['proof']['link'], target['_ingestion_fence'])
            count = db.execute('SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ?', ('linked-act:%',)).fetchone()[0]
        self.assertEqual(first, second)
        self.assertEqual(count, 1)

    def test_withdrawn_page_prevents_any_act_fetch(self):
        self.admitted()
        job = self.queue.claim(['ingestion_inspection'])
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete' WHERE record_key=?", (job['payload']['record_key'],))
        with patch('app.ingestion_linked_act_preview.fetch', side_effect=AssertionError('revoked')):
            self.assertNotEqual(process_job(self.repo, self.queue, job, self.snapshot), 'linked_act_fetched')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class LinkedActPreviewPostgresTest(LinkedActPreviewTest):
    from test_ingestion_contracts import IngestionPostgresTest
    repository = IngestionPostgresTest.repository
