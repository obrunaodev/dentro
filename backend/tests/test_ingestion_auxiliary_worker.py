"""Exercise declared auxiliary acquisition and archived admission through actual leased workers."""
import copy
import base64
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import URLError, HTTPError
from test_http_cache import Response

from app.ingestion_listing import request_listing
from app.ingestion_record_context import evidence_context
from app.ingestion_registry import reader_status
from app.ingestion_routes import set_route, RouteChanged
from app.ingestion_storage import encode
from app.ingestion_hierarchy_context import retain_hierarchy_dependencies
from collectors.browser_client import RenderedBody
from collectors.http_cache import _ResponseBody
from app.source_registry import SourceRegistry
from app.worker import process_job
from test_ingestion_auxiliary_heads import fixture_args
import test_ingestion_auxiliary_api as auxiliary
import test_ingestion_contracts as contracts


class CachedPublisher:
    def __init__(self, args):
        self.bodies = {args[0]['canonical_page_url']: bytes(args[1]), args[0]['script']['url']: bytes(args[2])}
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        body = self.bodies[request.full_url]
        tag = '"' + hashlib.sha256(body).hexdigest() + '"'
        if request.get_header('If-none-match') == tag:
            raise HTTPError(request.full_url, 304, 'Not modified', {}, None)
        response = Response(body, {'ETag': tag, 'Content-Type': 'text/html; charset=utf-8'
            if request.full_url.endswith('/one') else 'application/javascript'})
        response.geturl = lambda: request.full_url
        return response


class AuxiliaryWorkerAssertions:
    setUp = auxiliary.AuxiliaryParentTest.setUp
    prepare = auxiliary.AuxiliaryParentTest.prepare
    record = auxiliary.AuxiliaryParentTest.record
    candidate = auxiliary.AuxiliaryParentTest.candidate
    run_inspection_fetch = auxiliary.AuxiliaryParentTest.run_inspection_fetch
    inspected = auxiliary.AuxiliaryParentTest.inspected
    scan = auxiliary.AuxiliaryParentTest.scan
    retain = auxiliary.AuxiliaryParentTest.retain
    job = auxiliary.AuxiliaryParentTest.job
    institution_link = auxiliary.AuxiliaryParentTest.institution_link
    acquire = auxiliary.AuxiliaryParentTest.acquire

    def prepare_auxiliary(self):
        self.institution_link()
        entry, outcome, _ = self.acquire()
        self.assertEqual(outcome, 'organizer_reader_ready')
        self.args = fixture_args(entry)
        descriptor, _, _, _, _, _, capture, _ = self.args
        template = copy.deepcopy(entry['definition'])
        template['config'] = {'record_reader': {'mode': 'auxiliary_event', 'descriptor': descriptor, 'capture': capture, 'shell_policy': 'current_exact_script'}}
        entry['reader_template'] = template
        entry['definition'] = template
        registry = SourceRegistry(self.repo)
        registry.revise(entry, entry['revision'], 'explicit reviewed synthetic auxiliary protocol cohort')
        self.source = entry['id']
        with self.repo.connection() as db:
            for name in ('discovery_policy.json', 'coverage_policy.json'):
                payload = (Path(__file__).resolve().parents[1] / 'reference_data' / name).read_text()
                db.execute('INSERT INTO reference_datasets VALUES (?,?,?) ON CONFLICT DO NOTHING', (name, payload, 'isolated fixture'))
        self.queue.enqueue('source_validation', 'auxiliary-validation', {'source_id': self.source})
        self.assertEqual(self.run_worker('source_validation'), 'succeeded')
        self.entry = registry.get(self.source)
        self.assertTrue(self.entry['protocol_validation']['enumeration_verified'])
        self.assertFalse(self.entry['protocol_validation']['historical_coverage_verified'])
        set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'isolated auxiliary cohort'})

    def fetch(self, url, **options):
        descriptor, page, script, _, _, _, _, _ = self.args
        if url == descriptor['canonical_page_url']:
            return page
        if url == descriptor['script']['url']:
            return script
        raise AssertionError('Unexpected request: ' + url)

    def run_worker(self, kind, side_effect=None):
        job = self.queue.claim([kind])
        self.assertIsNotNone(job, kind)
        with patch('collectors.sources.fetch', side_effect=self.fetch), patch(
                'collectors.auxiliary_event_protocol.render_application_shell', side_effect=side_effect,
                return_value=self.args[3]):
            outcome = process_job(self.repo, self.queue, job, '/tmp/auxiliary-catalog.json')
        if outcome == 'retry':
            self.fail(self.queue.get(job['job_key'])['last_error'])
        return outcome

    def test_actual_validation_listing_and_admission_replay_four_immutable_objects(self):
        self.prepare_auxiliary()
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.source})
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        with self.repo.connection() as db:
            rows = db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=?', (self.source,)).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(reader_status(db, self.source)['state'], 'enumeration_ready')
        context = evidence_context(self.repo, self.source, rows[0]['record_key'], rows[0]['revision'])
        self.assertEqual(len(context['record']['observed_links']), 1)
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            grants = db.execute('SELECT workspace_id,payload FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchall()
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0]['workspace_id'], self.parent_workspace['id'])
            self.assertEqual(json.loads(grants[0]['payload'])['url'], 'https://organizer.example.org/docs/opening.pdf')

    def test_event_title_for_another_edital_never_joins_or_grants_files(self):
        self.prepare_auxiliary()
        self.change_api(title='Concurso público - Edital 02/2026')
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.source})
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        self.assertEqual(self.run_worker('ingestion_admission'), 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchone()[0], 0)

    def test_parent_identity_mismatch_cannot_create_a_second_edition(self):
        self.prepare_auxiliary()
        with self.repo.connection() as db:
            db.execute('UPDATE contest_workspaces SET identity_key=? WHERE id=?',
                       ('edition:legacy-mismatch', self.parent_workspace['id']))
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.source})
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            grants = db.execute('SELECT workspace_id FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchall()
            self.assertEqual({row['workspace_id'] for row in grants}, {self.parent_workspace['id']})
            self.assertEqual(db.execute("SELECT COUNT(*) FROM contest_workspaces WHERE id<>'workspace'").fetchone()[0], 1)

    def test_competing_workspace_cannot_borrow_parent_edition_edge(self):
        self.prepare_auxiliary()
        with self.repo.connection() as db:
            parent = db.execute('SELECT identity_key,payload FROM contest_workspaces WHERE id=?',
                                (self.parent_workspace['id'],)).fetchone()
            db.execute('UPDATE contest_workspaces SET identity_key=? WHERE id=?',
                       ('edition:legacy-mismatch', self.parent_workspace['id']))
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,0)',
                       ('competing-edition', parent['identity_key'], parent['payload']))
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.source})
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        self.assertEqual(self.run_worker('ingestion_admission'), 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchone()[0], 0)

    def test_owned_pdf_download_uses_only_the_exact_event_file_grant(self):
        from app.ingestion_downloads import download_owned_resource
        self.prepare_auxiliary()
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.source})
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        job = self.queue.claim(['ingestion_fetch'])
        self.assertIsNotNone(job)
        with patch('app.ingestion_downloads.fetch', return_value=b'%PDF-1.4\n%%EOF') as fetch:
            download_owned_resource(self.repo, job)
        self.assertEqual(fetch.call_args.args[0], 'https://organizer.example.org/docs/opening.pdf')
        self.assertEqual(fetch.call_args.kwargs['permission']['exact'], ['https://organizer.example.org/docs/opening.pdf'])
        self.assertNotIn('https://organizer.example.org/', fetch.call_args.kwargs['permission']['roots'])

    def test_owned_pdf_permission_is_revoked_with_institution_or_changed_event(self):
        from app.ingestion_permissions import require_resource_permission
        self.prepare_auxiliary()
        definition = {**self.entry['definition'], 'registry_id': self.source}
        request_listing(self.repo, self.source, definition)
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchone()
            target = {'context': {'ownership': 'container', 'permission': {'workspace_id': grant['workspace_id'],
                'resource_key': grant['resource_key'], 'unit_key': grant['unit_key']}}}
            require_resource_permission(db, target)
        self.change_api(title='Concurso público atualizado')
        request_listing(self.repo, self.source, definition, refresh_token='2099-01-01T00:00:00Z')
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        with self.repo.connection() as db, self.assertRaises(RouteChanged):
            require_resource_permission(db, target)
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            require_resource_permission(db, target)
        registry = SourceRegistry(self.repo)
        parent = registry.get(self.parent_source)
        parent['authority_status'] = 'rejected'
        registry.revise(parent, parent['revision'], 'revoke institution after exact event admission')
        with self.repo.connection() as db, self.assertRaises(RouteChanged):
            require_resource_permission(db, target)

    def change_api(self, **fields):
        values = json.loads(base64.b64decode(self.args[4]['event']['body_base64']))
        values.update(fields)
        raw = json.dumps(values).encode()
        report = copy.deepcopy(self.args[4])
        report['event'].update(body_base64=base64.b64encode(raw).decode(), sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
        self.args[4] = report
        self.args[3] = RenderedBody(bytes(self.args[3]), {**self.args[3].browser_evidence, 'capture': report})

    def test_successful_nonmember_response_withdraws_only_current_event_and_queues_retraction(self):
        self.prepare_auxiliary()
        definition = {**self.entry['definition'], 'registry_id': self.source}
        request_listing(self.repo, self.source, definition)
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        with self.repo.connection() as db:
            row = db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
        context = evidence_context(self.repo, self.source, row['record_key'], row['revision'])
        # Deliberate synthetic cache pointer; native legal identity is still unconfirmed.
        payload = {'id': 'workspace', 'identity_evidence': {'source_id': self.source,
            'record_key': row['record_key'], 'record_revision': row['revision']}}
        with self.repo.connection() as db:
            db.execute("UPDATE contest_workspaces SET payload=? WHERE id='workspace'", (encode(payload),))
            retain_hierarchy_dependencies(db, context, payload)
        self.change_api(event='another-explicit-event')
        request_listing(self.repo, self.source, definition, refresh_token='2099-01-01T00:00:00Z')
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, self.source, row['record_key'], row['revision'])
        with self.repo.connection() as db:
            head = json.loads(db.execute('SELECT payload FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone()[0])
            self.assertEqual(head['auxiliary_map'], {})
            self.assertEqual(head['auxiliary_membership'], 'absent')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_invalidations WHERE source_id=?', (self.source,)).fetchone()[0], 1)

    def test_changed_api_content_fences_old_record_and_script_failure_keeps_observed_head(self):
        self.prepare_auxiliary()
        definition = {**self.entry['definition'], 'registry_id': self.source}
        request_listing(self.repo, self.source, definition)
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        with self.repo.connection() as db:
            old = dict(db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=?', (self.source,)).fetchone())
        self.change_api(title='Concurso público atualizado')
        request_listing(self.repo, self.source, definition, refresh_token='2099-01-01T00:00:00Z')
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, self.source, old['record_key'], old['revision'])
        with self.repo.connection() as db:
            current = dict(db.execute('SELECT * FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone())
        with self.repo.connection() as db:
            latest = db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
        context = evidence_context(self.repo, self.source, latest['record_key'], latest['revision'])
        pointer = {'id': 'workspace', 'identity_evidence': {'source_id': self.source,
            'record_key': latest['record_key'], 'record_revision': latest['revision']}}
        with self.repo.connection() as db:
            db.execute("UPDATE contest_workspaces SET payload=? WHERE id='workspace'", (encode(pointer),))
            retain_hierarchy_dependencies(db, context, pointer)
        original_script = self.args[2]
        raw = self.args[2] + b'changed script'
        self.args[2] = _ResponseBody(raw, {**self.args[2].http_evidence, 'sha256': hashlib.sha256(raw).hexdigest()})
        request_listing(self.repo, self.source, definition, refresh_token='2099-01-02T00:00:00Z')
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        with self.repo.connection() as db:
            changed = dict(db.execute('SELECT * FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone())
            payload = json.loads(changed['payload'])
            self.assertFalse(payload['auxiliary_qualified'])
            self.assertEqual(payload['auxiliary_map'], json.loads(current['payload'])['auxiliary_map'])
            self.assertEqual(changed['sha256'], current['sha256'])
            latest = db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, self.source, latest['record_key'], latest['revision'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_invalidations WHERE source_id=?', (self.source,)).fetchone()[0], 1)
        self.args[2] = original_script
        request_listing(self.repo, self.source, definition, refresh_token='2099-01-03T00:00:00Z')
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        evidence_context(self.repo, self.source, latest['record_key'], latest['revision'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_invalidations WHERE source_id=?', (self.source,)).fetchone()[0], 2)

    def test_real_http_cache_304_shell_and_script_replay_through_public_collector(self):
        from collectors.registry import collect_target
        from collectors.auxiliary_event_records import replay_auxiliary_record
        self.prepare_auxiliary()
        definition = {**self.entry['definition'], 'registry_id': self.source}
        publisher = CachedPublisher(self.args)
        batches = []
        with patch('collectors.sources.build_opener', return_value=publisher), patch(
                'collectors.auxiliary_event_protocol.render_application_shell', return_value=self.args[3]):
            for _ in range(2):
                batches.append(collect_target(definition, inventory_only=True, document_limit=0, page_limit=1, force_refresh=True))
        self.assertTrue(all(batch['status'] == 'partial' for batch in batches), batches)
        self.assertEqual(len(publisher.requests), 4)
        self.assertTrue(all(request.has_header('If-none-match') for request in publisher.requests[2:]))
        head = batches[-1]['search_batch']['pages'][0]
        self.assertEqual(head['auxiliary_proof']['shell']['http_evidence']['status'], 304)
        self.assertEqual(head['auxiliary_proof']['original_script']['http_evidence']['status'], 304)
        replay_auxiliary_record(batches[-1]['observations'][0])
        self.assertEqual(batches[0]['observations'][0]['record_locator'], batches[1]['observations'][0]['record_locator'])

    def test_successful_shell_script_removal_or_duplication_withdraws_and_restores_current_proof(self):
        self.prepare_auxiliary()
        definition = {**self.entry['definition'], 'registry_id': self.source}
        request_listing(self.repo, self.source, definition)
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        with self.repo.connection() as db:
            original_row = db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
        original = self.args[1]
        duplicate = bytes(original).replace(b'</html>', ('<script src="' + self.args[0]['script']['url'] + '"></script></html>').encode())
        for index, raw in enumerate((b'<html>Application script unavailable</html>', duplicate), 1):
            with self.subTest(reference='removed' if index == 1 else 'duplicated'):
                self.args[1] = _ResponseBody(raw, {**original.http_evidence, 'sha256': hashlib.sha256(raw).hexdigest()})
                request_listing(self.repo, self.source, definition, refresh_token=f'2099-01-0{index * 2}T00:00:00Z')
                self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
                with self.assertRaises(RouteChanged):
                    evidence_context(self.repo, self.source, original_row['record_key'], original_row['revision'])
                with self.repo.connection() as db:
                    gap = json.loads(db.execute('SELECT payload FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone()[0])
                    self.assertFalse(gap['auxiliary_qualified'])
                    self.assertEqual(gap['auxiliary_dependency_gap']['reason'], 'reviewed_script_reference_changed')
                self.args[1] = original
                request_listing(self.repo, self.source, definition, refresh_token=f'2099-01-0{index * 2 + 1}T00:00:00Z')
                self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
                evidence_context(self.repo, self.source, original_row['record_key'], original_row['revision'])

    def test_routine_shell_change_preserves_exact_script_recipe_and_record_budget(self):
        self.prepare_auxiliary()
        definition = {**self.entry['definition'], 'registry_id': self.source}
        request_listing(self.repo, self.source, definition)
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        with self.repo.connection() as db:
            old = dict(db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=?', (self.source,)).fetchone())
        original = self.args[1]
        raw = bytes(original).replace(b'</html>', b'<footer>Changed public chrome</footer></html>')
        self.args[1] = _ResponseBody(raw, {**original.http_evidence, 'sha256': hashlib.sha256(raw).hexdigest()})
        request_listing(self.repo, self.source, definition, refresh_token='2099-01-01T00:00:00Z')
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        context = evidence_context(self.repo, self.source, old['record_key'], old['revision'])
        self.assertEqual(context['record_revision'], old['revision'])
        with self.repo.connection() as db:
            current = db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=?', (self.source,)).fetchall()
            self.assertEqual([dict(row) for row in current], [old])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_invalidations WHERE source_id=?', (self.source,)).fetchone()[0], 0)

    def test_parent_revoked_during_capture_cannot_commit_qualified_event(self):
        self.prepare_auxiliary()
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.source})
        def revoke(*args, **kwargs):
            registry = SourceRegistry(self.repo)
            entry = registry.get(self.source)
            entry['authority_status'] = 'rejected'
            registry.revise(entry, entry['revision'], 'actual capture boundary authority withdrawal')
            return self.args[3]
        self.assertEqual(self.run_worker('ingestion_listing', side_effect=revoke), 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone()[0], 0)

    def test_paused_route_or_expired_lease_during_capture_cannot_publish_a_head(self):
        self.prepare_auxiliary()
        definition = {**self.entry['definition'], 'registry_id': self.source}
        request_listing(self.repo, self.source, definition)
        def pause(*args, **kwargs):
            set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'actual capture boundary pause'})
            return self.args[3]
        self.assertEqual(self.run_worker('ingestion_listing', side_effect=pause), 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone()[0], 0)
        set_route(self.repo, 'source:' + self.source, 'v2', 2, {'reason': 'isolated resume'})
        request_listing(self.repo, self.source, definition, refresh_token='2099-01-01T00:00:00Z')
        def expire(*args, **kwargs):
            with self.repo.connection() as db:
                db.execute("UPDATE worker_jobs SET lease_until=0 WHERE kind='ingestion_listing' AND state='running'")
            return self.args[3]
        self.assertEqual(self.run_worker('ingestion_listing', side_effect=expire), 'lease_lost')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone()[0], 0)

    def test_failed_capture_does_not_withdraw_existing_current_map(self):
        self.prepare_auxiliary()
        definition = {**self.entry['definition'], 'registry_id': self.source}
        request_listing(self.repo, self.source, definition)
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        with self.repo.connection() as db:
            before = dict(db.execute('SELECT * FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone())
        request_listing(self.repo, self.source, definition, refresh_token='2099-01-01T00:00:00Z')
        self.assertEqual(self.run_worker('ingestion_listing', side_effect=URLError('bounded unavailable renderer')), 'ready')
        with self.repo.connection() as db:
            after = dict(db.execute('SELECT * FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone())
            self.assertEqual(before, after)


class AuxiliaryWorkerSqliteTest(AuxiliaryWorkerAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class AuxiliaryWorkerPostgresTest(AuxiliaryWorkerAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
