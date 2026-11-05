"""Scoped original section previews precede native PDF identity and owned permissions."""
import base64
import gzip
import hashlib
import stat
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import json
import os
import time
from datetime import datetime, timedelta, timezone
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ingestion_institution_sections import acquire_institution_sections
from app.ingestion_listing import request_listing
from app.ingestion_registry import validate_reader_result
from app.ingestion_storage import transaction
from app.worker import process_job
from test_ingestion_admission import AdmissionAssertions
from test_ingestion_integrated_release import IntegratedReleaseAssertions
from test_ingestion_lead_inspection import HEADER, opening_pdf
from test_ingestion_connected_merge import HeldSupervisor
from test_ingestion_section_scope import body, group
import test_ingestion_contracts as contracts

PDF = 'https://publisher.example.org/one.pdf'


def publication(url=PDF):
    return '<ul><li>11/10/2026: ' + HEADER + '<ul><li><a href="' + url + '">Formato PDF</a></li></ul></li></ul>'


class SectionLeadAssertions:
    setUp = IntegratedReleaseAssertions.setUp

    def prepare(self, institution='INSTITUICAO FEDERAL', role='institution'):
        return AdmissionAssertions.prepare(self, institution, role)

    def initial(self, content):
        # Keep claimed leases visible; advancing the queue must use the real worker.
        current = self.registry.get(self.source)
        acquired, result = {**current, 'label': current['definition']['label']}, {}
        self.assertTrue(acquire_institution_sections(acquired, content, {}, result), result)
        current['definition'] = acquired['proposed_definition']
        self.registry.revise(current, current['revision'], 'isolated typed sections worker fixture')
        current = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, current, result)
        request_listing(self.repo, self.source, {**current['definition'], 'registry_id': self.source})
        with patch('collectors.sources.fetch', return_value=content):
            self.run_kind('ingestion_listing')
        jobs = []
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            jobs.append(job)
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'waiting_inspection')
        self.assertTrue(jobs)
        with self.repo.connection() as db:
            records = db.execute('SELECT record_key,payload FROM discovery_records WHERE source_id=?', (self.source,)).fetchall()
        self.focus = next(row['record_key'] for row in records if json.loads(row['payload'])['title'] == 'Analista')
        self.held = []
        self.target = {**current['definition'], 'registry_id': self.source}
        return current

    def run_kind(self, kind):
        job = self.queue.claim([kind])
        while job is not None and hasattr(self, 'focus') and job['payload'].get('record_key') is not None and job['payload']['record_key'] != self.focus:
            self.held.append(job)
            job = self.queue.claim([kind])
        self.assertIsNotNone(job, self.queue.list())
        return process_job(self.repo, self.queue, job, self.snapshot)

    def preview_html(self):
        with patch('app.ingestion_lead_inspection.fetch', side_effect=AssertionError('section HTML must use original archive')):
            self.assertEqual(self.run_kind('ingestion_inspection'), 'awaiting_inspection_cpu')
            return self.run_kind('ingestion_inspection_cpu')

    def owned_section(self, content):
        self.initial(content)
        self.assertEqual(self.preview_html(), 'awaiting_lead_pdf')
        with patch('app.ingestion_lead_inspection.fetch', return_value=opening_pdf()):
            self.assertEqual(self.run_kind('ingestion_inspection'), 'awaiting_inspection_cpu')
        self.assertEqual(self.run_kind('ingestion_inspection_cpu'), 'inspection_verified')
        self.assertEqual(self.run_kind('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            return dict(db.execute('SELECT * FROM ingestion_resource_grants WHERE active=1').fetchone())

    def refresh_root(self, content, offset):
        request_listing(self.repo, self.source, self.target,
            refresh_token=(datetime.now(timezone.utc) + timedelta(seconds=offset)).isoformat())
        with patch('collectors.sources.fetch', return_value=content):
            self.assertIn(self.run_kind('ingestion_listing'), ('ready', 'blocked'))

    def project_owned(self):
        from app.ingestion_hierarchy_invalidation import dispatch_hierarchy_invalidations
        from app.ingestion_projection import dispatch_workspace_projections
        for kind in ('ingestion_reconcile', 'ingestion_facts'):
            for _ in range(8):
                job = self.queue.claim([kind])
                if job is None:
                    break
                self.assertIn(process_job(self.repo, self.queue, job, self.snapshot),
                    ('succeeded', 'checkpointed', 'facts_complete', 'facts_continued'))
            else:
                self.fail('Section fixture exceeded bounded owned processing turns')
        dispatch_hierarchy_invalidations(self.repo)
        dispatch_workspace_projections(self.repo, {self.source})
        self.assertEqual(self.run_kind('ingestion_project'), 'workspace_projected')

    def test_generated_ids_root_position_and_sibling_changes_reuse_original_native_proof_and_budget(self):
        from app.ingestion_permissions import _current_grant
        own = group('one', 'Analista', publication())
        sibling = group('two', 'Técnico', '<p>Outra publicação</p>')
        original = body(own + sibling)
        grant = self.owned_section(original)
        with self.repo.connection() as db:
            before = dict(db.execute('SELECT revision,payload,budget FROM discovery_records WHERE source_id=? AND record_key=?',
                (self.source, self.focus)).fetchone())
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
            inspection = db.execute("SELECT payload FROM ingestion_inspection_evidence WHERE state='verified'").fetchone()[0]
        rotated = body('<p>New sibling before cards</p>' + own.replace('head_one', 'head_fresh').replace('panel_one', 'panel_fresh')
                       + sibling.replace('Outra publicação', 'Outra publicação atualizada'))
        self.refresh_root(rotated, 1)
        with self.repo.connection() as db:
            after = dict(db.execute('SELECT revision,payload,budget FROM discovery_records WHERE source_id=? AND record_key=?',
                (self.source, self.focus)).fetchone())
            self.assertEqual(after, before)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
            self.assertEqual(db.execute("SELECT payload FROM ingestion_inspection_evidence WHERE state='verified'").fetchone()[0], inspection)
            self.assertTrue(_current_grant(db, grant, {'ownership': 'container'}))
            current = json.loads(db.execute('SELECT payload FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone()[0])
            self.assertNotEqual(current['sha256'], json.loads(before['payload'])['listing_evidence']['sha256'])

    def test_removed_section_fences_permission_and_catalog_restoration_reuses_native_receipt(self):
        from app.catalog_projection import catalog_items, dispatch_catalog
        from app.ingestion_hierarchy_invalidation import hierarchy_publication_pending
        from app.ingestion_permissions import _current_grant
        from app.snapshot import read_snapshot
        own = group('one', 'Analista', publication())
        sibling = group('two', 'Técnico', '<p>Outra publicação</p>')
        original = body(own + sibling)
        grant = self.owned_section(original)
        self.project_owned()
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (grant['workspace_id'],)).fetchone()[0])
            self.assertEqual(workspace['catalog_decision']['inclusion'], 'active', workspace['catalog_decision'])
        dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 60)
        self.assertEqual(self.run_kind('catalog_publish'), 'succeeded')
        self.assertIn(workspace['id'], {item['id'] for item in read_snapshot(self.snapshot)['items']})
        self.refresh_root(body(sibling), 1)
        with self.repo.connection() as db:
            self.assertFalse(_current_grant(db, grant, {'ownership': 'container'}))
            self.assertTrue(hierarchy_publication_pending(db))
        self.project_owned()
        self.assertNotIn(workspace['id'], {item['id'] for item in catalog_items(self.repo)})
        with self.repo.connection() as db:
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        self.refresh_root(original, 2)
        self.project_owned()
        with self.repo.connection() as db:
            restored = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (grant['workspace_id'],)).fetchone()[0])
            self.assertEqual(restored['catalog_decision']['inclusion'], 'active', restored['catalog_decision'])
            self.assertTrue(_current_grant(db, grant, {'ownership': 'container'}))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
            self.assertFalse(hierarchy_publication_pending(db))
        dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 120)
        self.assertEqual(self.run_kind('catalog_publish'), 'succeeded')
        self.assertIn(workspace['id'], {item['id'] for item in read_snapshot(self.snapshot)['items']})

    def test_actual_section_archive_and_native_pdf_create_only_its_exact_owned_grant(self):
        self.initial(body(group('one', 'Analista', publication()) + group('two', 'Técnico', '<p>Outra publicação</p>')))
        self.assertEqual(self.preview_html(), 'awaiting_lead_pdf')
        with patch('app.ingestion_lead_inspection.fetch', return_value=opening_pdf()) as fetch:
            self.assertEqual(self.run_kind('ingestion_inspection'), 'awaiting_inspection_cpu')
        self.assertEqual(fetch.call_args.args[0], PDF)
        self.assertEqual(fetch.call_args.kwargs['permission'], {'roots': [], 'exact': [PDF]})
        self.assertEqual(self.run_kind('ingestion_inspection_cpu'), 'inspection_verified')
        self.assertEqual(self.run_kind('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            grants = db.execute('SELECT payload FROM ingestion_resource_grants WHERE active=1').fetchall()
            self.assertEqual([json.loads(row['payload'])['url'] for row in grants], [PDF])
            inspection = json.loads(db.execute("SELECT payload FROM ingestion_inspection_evidence WHERE state='verified'").fetchone()[0])
            self.assertIn('section_proof', inspection)
            self.assertEqual([link['url'] for link in inspection['links']], [PDF])

    def test_sibling_opening_pdf_is_not_borrowed_by_panel_without_its_own_row(self):
        self.initial(body(group('one', 'Analista', '<p>Sem edital de abertura</p>')
                          + group('two', 'Técnico', publication())))
        self.assertEqual(self.preview_html(), 'inspection_incomplete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            evidence = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            self.assertEqual(evidence['reason'], 'unique_opening_pdf_link_unconfirmed')

    def test_original_nine_interface_groups_remain_unowned_after_cpu_preview(self):
        artifact = json.loads((Path(__file__).resolve().parents[2]
            / 'tests/fixtures/collectors/institution_sections_rendered.json').read_text())
        content = gzip.decompress(base64.b64decode(artifact['body']))
        self.initial(content)
        jobs = []
        while (job := self.queue.claim(['ingestion_inspection'])) is not None:
            jobs.append(job)
        self.assertEqual(len(jobs), 9)
        with patch('app.ingestion_lead_inspection.fetch', side_effect=AssertionError('preview uses original archives only')):
            for job in jobs:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'awaiting_inspection_cpu')
                cpu = self.queue.claim(['ingestion_inspection_cpu'])
                self.assertIsNotNone(cpu)
                self.assertIn(process_job(self.repo, self.queue, cpu, self.snapshot),
                              ('awaiting_lead_pdf', 'inspection_incomplete'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            records = db.execute('SELECT payload FROM discovery_records WHERE source_id=?', (self.source,)).fetchall()
            self.assertEqual(len(records), 9)
            self.assertTrue(all(json.loads(row['payload'])['contest_metadata']['notice_id'] is None for row in records))
            self.assertTrue(all(json.loads(row['payload'])['published_at'] is None for row in records))
            head = json.loads(db.execute('SELECT payload FROM ingestion_hierarchy_pages WHERE source_id=?', (self.source,)).fetchone()[0])
            self.assertEqual(len(head['section_map']), 9)
            self.assertEqual(head['sha256'], artifact['sha256'])

    def test_large_supported_section_context_runs_through_real_cpu_without_argv_payload(self):
        from app.ingestion_lead_links import section_lead_scope
        from app.ingestion_record_context import evidence_context
        links = ''.join('<a href="https://publisher.example.org/annex/' + str(index) + '-' + 'x' * 550
                        + '.pdf">Anexo</a>' for index in range(200))
        self.initial(body(group('one', 'Analista', publication() + links)))
        with self.repo.connection() as db:
            revision = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                                  (self.source, self.focus)).fetchone()[0]
        context = evidence_context(self.repo, self.source, self.focus, revision)
        self.assertGreater(len(json.dumps(section_lead_scope(context)).encode()), 128 * 1024)
        self.assertEqual(self.preview_html(), 'awaiting_lead_pdf')
        from app.ingestion_controlled_process import controlled_receipt_directory
        from app.ingestion_lead_links import read_section_input
        with self.repo.connection() as db:
            turn = db.execute('SELECT id,payload FROM processing_turns').fetchone()
            pinned = json.loads(turn['payload'])['input']['section_context_sha256']
        path = controlled_receipt_directory() / 'section-inputs' / (turn['id'] + '.json')
        self.assertFalse(path.exists())
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        from app.ingestion_storage import encode
        self.assertEqual(hashlib.sha256(encode(section_lead_scope(context)).encode()).hexdigest(), pinned)

    def test_unconfirmed_cpu_exit_retains_private_context_input(self):
        from app.ingestion_controlled_process import controlled_receipt_directory
        from app.ingestion_lead_links import read_section_input
        from app.pdf_text import ExtractionError
        self.initial(body(group('one', 'Analista', publication())))
        self.assertEqual(self.run_kind('ingestion_inspection'), 'awaiting_inspection_cpu')
        with patch('app.ingestion_lead_inspection.run_controlled_process', side_effect=ExtractionError('fixture unconfirmed exit')):
            self.assertEqual(self.run_kind('ingestion_inspection_cpu'), 'retry')
        with self.repo.connection() as db:
            turn = db.execute('SELECT id,payload FROM processing_turns').fetchone()
            pinned = json.loads(turn['payload'])['input']['section_context_sha256']
        path = controlled_receipt_directory() / 'section-inputs' / (turn['id'] + '.json')
        self.assertTrue(path.exists())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), pinned)
        self.assertEqual(read_section_input(str(path), pinned)['record']['record_key'], self.focus)
        with self.assertRaises(ValueError):
            read_section_input(str(path), '0' * 64)

    def test_real_finished_cpu_result_cannot_commit_after_current_section_changed(self):
        original = body(group('one', 'Analista', publication()))
        self.initial(original)
        self.assertEqual(self.run_kind('ingestion_inspection'), 'awaiting_inspection_cpu')
        job = self.queue.claim(['ingestion_inspection_cpu'])
        started, release, pinned = Event(), Event(), {}
        popen = subprocess.Popen
        def held(command, **options):
            process = popen(command, **options)
            if len(command) > 2 and command[2] == 'app.ingestion_supervisor':
                return HeldSupervisor(process, started, release, pinned, self.repo)
            return process
        with ThreadPoolExecutor(max_workers=1) as pool:
            with patch('app.ingestion_controlled_process.subprocess.Popen', side_effect=held):
                worker = pool.submit(process_job, self.repo, self.queue, job, self.snapshot)
                try:
                    self.assertTrue(started.wait(10), 'actual scoped CPU process did not finish')
                    self.refresh_root(original.replace(b'one.pdf', b'changed.pdf'), 1)
                finally:
                    release.set()
                self.assertEqual(worker.result(timeout=10), 'superseded')
        self.assertTrue(pinned['supervisor_result']['receipt']['confirmed_exit'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_inspection_evidence WHERE state='verified'").fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                (self.source, self.focus)).fetchone()[0], 2)

    def test_wrong_native_operative_issuer_never_creates_owned_section_grant(self):
        self.initial(body(group('one', 'Analista', publication())))
        self.assertEqual(self.preview_html(), 'awaiting_lead_pdf')
        with patch('app.ingestion_lead_inspection.fetch', return_value=opening_pdf('OUTRA INSTITUICAO')):
            self.assertEqual(self.run_kind('ingestion_inspection'), 'awaiting_inspection_cpu')
        self.assertEqual(self.run_kind('ingestion_inspection_cpu'), 'inspection_incomplete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)


class SectionLeadSqliteTest(SectionLeadAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class SectionLeadPostgresTest(SectionLeadAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
