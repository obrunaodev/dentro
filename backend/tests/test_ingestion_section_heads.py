"""Replay immutable section receipts while fencing current semantic root membership."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import hashlib
import os
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from app.bootstrap_discovery import initialize_discovery
from app.dispatcher import dispatch_discovery
from app.ingestion_authority import publisher_scope
from app.ingestion_discovery import reserve_inspection
from app.ingestion_hierarchy_context import retain_hierarchy_dependencies
from app.ingestion_hierarchy_invalidation import dispatch_hierarchy_invalidations, hierarchy_publication_pending
from app.ingestion_institution_sections import acquire_institution_sections
from app.ingestion_listing import request_listing
from app.ingestion_record_context import evidence_context, require_record_context
from app.ingestion_routes import RouteChanged
from app.ingestion_storage import encode
from pathlib import Path
import test_ingestion_institution_hierarchy as hierarchy
import test_ingestion_institution_sections as sections
import test_ingestion_contracts as contracts

URL = hierarchy.ROOT


class SectionHeadAssertions:
    setUp = hierarchy.InstitutionHierarchyWorkerSqliteTest.setUp
    prepare = hierarchy.InstitutionHierarchyWorkerSqliteTest.prepare
    record = hierarchy.InstitutionHierarchyWorkerSqliteTest.record
    run_job = hierarchy.InstitutionHierarchyWorkerSqliteTest.run_job
    select = hierarchy.InstitutionHierarchyWorkerSqliteTest.select

    def section_fixture(self, body=None):
        if body is None:
            body = sections.page(sections.group('one') + sections.group('two', 'Técnico'))
        entry = self.registry.get(self.source)
        entry.update(kind='institution', url=URL, definition=None, authority_status='approved')
        entry['authority_review'] = {'reviewer_id': self.owner, 'evidence_url': URL, 'verified_namespace': URL,
            'verified_scope': publisher_scope(entry), 'verified_institution': 'Instituição Federal'}
        result = {}
        self.assertTrue(acquire_institution_sections(entry, body, {}, result), result)
        # Explicit technical-cohort bootstrap: this test verifies declared reader
        # execution, not an automatic legal-authority approval or new-site discovery.
        entry['definition'] = entry.pop('proposed_definition')
        self.registry.revise(entry, entry['revision'], 'isolated reviewed sections reader fixture')
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        with self.repo.connection() as db:
            db.execute('INSERT INTO source_validation_tasks(source_id,next_check_at) VALUES (?,0) ON CONFLICT(source_id) DO UPDATE SET next_check_at=0', (self.source,))
        dispatch_discovery(self.repo, self.queue, int(time.time()))
        with patch('app.source_validation.fetch', return_value=body), patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(self.run_job(['source_validation']), 'succeeded')
        self.assertEqual(self.registry.get(self.source)['reader']['state'], 'enumeration_ready', self.registry.get(self.source).get('protocol_validation'))
        self.target = self.select()
        self.refresh(body)
        with self.repo.connection() as db:
            rows = db.execute('SELECT record_key,revision FROM discovery_records ORDER BY record_key').fetchall()
        contexts = [evidence_context(self.repo, self.target['id'], row['record_key'], row['revision']) for row in rows]
        return body, contexts

    def refresh(self, body):
        request_listing(self.repo, self.target['id'], self.target, refresh_token=datetime.now(timezone.utc).isoformat())
        with patch('collectors.sources.fetch', return_value=body):
            outcome = self.run_job(['ingestion_listing'])
            if outcome == 'ready':
                outcome = self.run_job(['ingestion_listing'])
            self.assertEqual(outcome, 'blocked')

    def bind_cache_pointer(self, context):
        payload = {'id': 'section-workspace', 'source_url': URL, 'identity_evidence': {
            'source_id': context['source_id'], 'record_key': context['record_key'], 'record_revision': context['record_revision']}}
        with self.repo.connection() as db:
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,0)',
                       (payload['id'], payload['id'], encode(payload)))
            retain_hierarchy_dependencies(db, context, payload)

    def test_random_control_ids_keep_original_record_archive_and_spent_inspection_budget(self):
        body, contexts = self.section_fixture()
        self.assertEqual(self.run_job(['ingestion_admission']), 'waiting_inspection')
        job = self.queue.claim(['ingestion_inspection'])
        context = next(value for value in contexts if value['record_key'] == job['payload']['record_key'])
        self.assertTrue(reserve_inspection(self.repo, job, context['record_key'], context['record_revision'], {'page_fetches': 1})['allowed'])
        self.bind_cache_pointer(context)
        changed = body.replace(b'head_one', b'head_random_19').replace(b'panel_one', b'panel_random_19')
        self.refresh(changed)
        current = evidence_context(self.repo, context['source_id'], context['record_key'], context['record_revision'])
        self.assertEqual(current['record'], context['record'])
        with self.repo.connection() as db:
            require_record_context(db, context)
            self.assertEqual(json.loads(db.execute('SELECT budget FROM discovery_records WHERE record_key=?', (context['record_key'],)).fetchone()[0])['page_fetches'], 1)
            self.assertFalse(hierarchy_publication_pending(db))
            self.assertNotEqual(json.loads(db.execute('SELECT payload FROM ingestion_hierarchy_pages').fetchone()[0])['sha256'], context['record']['listing_evidence']['sha256'])

    def test_removed_group_revokes_only_its_current_semantic_membership_and_restoration_requeues(self):
        original, contexts = self.section_fixture()
        removed = next(context for context in contexts if context['record']['title'] == 'Analista')
        kept = next(context for context in contexts if context['record']['title'] == 'Técnico')
        self.bind_cache_pointer(removed)
        self.refresh(sections.page(sections.group('two', 'Técnico')))
        with self.repo.connection() as db:
            with self.assertRaises(RouteChanged):
                require_record_context(db, removed)
            require_record_context(db, kept)
            self.assertTrue(hierarchy_publication_pending(db))
        dispatch_hierarchy_invalidations(self.repo)
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_projection_requests SET applied_generation=desired_generation')
        self.refresh(original)
        with self.repo.connection() as db:
            require_record_context(db, removed)
            self.assertTrue(hierarchy_publication_pending(db))

    def test_observed_unsupported_root_revokes_old_groups_but_transport_failure_does_not(self):
        body, contexts = self.section_fixture()
        self.bind_cache_pointer(contexts[0])
        request_listing(self.repo, self.target['id'], self.target, refresh_token=datetime.now(timezone.utc).isoformat())
        from urllib.error import URLError
        with patch('collectors.sources.fetch', side_effect=URLError('unavailable')):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        with self.repo.connection() as db:
            require_record_context(db, contexts[0])
        # Retry the same actual job immediately; changing only its availability is
        # the database/network boundary, not a replacement internal worker result.
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET available_at=0 WHERE kind='ingestion_listing'")
        with patch('collectors.sources.fetch', return_value=b'<main>Maintenance page</main>'):
            self.assertEqual(self.run_job(['ingestion_listing']), 'blocked')
        with self.repo.connection() as db:
            with self.assertRaises(RouteChanged):
                require_record_context(db, contexts[0])
            self.assertEqual(json.loads(db.execute('SELECT payload FROM ingestion_hierarchy_pages').fetchone()[0])['section_map'], {})

    def test_observed_unsupported_charset_is_archived_without_inventing_decoding_proof(self):
        _, contexts = self.section_fixture()
        self.bind_cache_pointer(contexts[0])
        self.refresh(b'<meta charset="unsupported"><main>maintenance</main>')
        with self.repo.connection() as db:
            with self.assertRaises(RouteChanged):
                require_record_context(db, contexts[0])
            head = json.loads(db.execute('SELECT payload FROM ingestion_hierarchy_pages').fetchone()[0])
            self.assertEqual(head['section_map'], {})
            self.assertNotIn('encoding_evidence', head)

    def test_long_tail_and_literal_href_changes_advance_record_but_sibling_movement_does_not(self):
        first = sections.group('one').replace('</a>', '</a>' + 'x' * 7000 + 'A')
        body = sections.page(first + sections.group('two', 'Técnico'))
        _, contexts = self.section_fixture(body)
        kept = next(context for context in contexts if context['record']['title'] == 'Técnico')
        previous = next(context for context in contexts if context['record']['title'] == 'Analista')
        for _ in contexts:
            self.assertEqual(self.run_job(['ingestion_admission']), 'waiting_inspection')
        for _ in contexts:
            job = self.queue.claim(['ingestion_inspection'])
            self.assertIsNotNone(job)
            reserve_inspection(self.repo, job, job['payload']['record_key'], job['payload']['record_revision'], {'page_fetches': 1})
        # A long-tail change must revise the actual stored record even when the
        # short discovery excerpt stays byte-for-byte identical.
        changed = body.replace(('x' * 7000 + 'A').encode(), ('x' * 7000 + 'B').encode()).replace(b'opening.pdf', b'amended.pdf', 1)
        self.refresh(changed)
        with self.repo.connection() as db:
            after = db.execute('SELECT revision,payload,budget FROM discovery_records WHERE record_key=?', (previous['record_key'],)).fetchone()
            self.assertGreater(after['revision'], previous['record_revision'])
            self.assertEqual(json.loads(after['payload'])['excerpt'], previous['record']['excerpt'])
            self.assertEqual(json.loads(after['budget'])['page_fetches'], 0)
            self.assertEqual(json.loads(db.execute('SELECT budget FROM discovery_records WHERE record_key=?', (kept['record_key'],)).fetchone()[0])['page_fetches'], 1)
            with self.assertRaises(RouteChanged):
                require_record_context(db, previous)
            require_record_context(db, kept)
        # Moving an unchanged sibling changes its original locator, not its
        # interpreted section content or existing archive ownership.
        moved = sections.page(sections.group('two', 'Técnico') + first.replace('opening.pdf', 'amended.pdf'))
        self.refresh(moved)
        with self.repo.connection() as db:
            require_record_context(db, kept)
            self.assertEqual(db.execute('SELECT revision FROM discovery_records WHERE record_key=?', (kept['record_key'],)).fetchone()[0], kept['record_revision'])

    def test_observed_base_and_transport_interpretation_changes_fence_identical_text(self):
        body, contexts = self.section_fixture()
        from collectors.http_cache import _ResponseBody
        interpreted = _ResponseBody(body, {'url': URL, 'final_url': URL, 'status': 200, 'content_type': 'text/html; charset=utf-8', 'sha256': hashlib.sha256(body).hexdigest()})
        self.refresh(interpreted)
        with self.repo.connection() as db:
            with self.assertRaises(RouteChanged):
                require_record_context(db, contexts[0])
        with self.repo.connection() as db:
            row = db.execute('SELECT record_key,revision FROM discovery_records ORDER BY record_key LIMIT 1').fetchone()
        with self.repo.connection() as db:
            record = json.loads(db.execute('SELECT payload FROM discovery_records WHERE record_key=?', (row['record_key'],)).fetchone()[0])
            head = json.loads(db.execute('SELECT payload FROM ingestion_hierarchy_pages').fetchone()[0])
            self.assertEqual(head['section_map'][row['record_key']]['html_decoding'], record['html_decoding'])
        current = evidence_context(self.repo, self.target['id'], row['record_key'], row['revision'])
        redirected = _ResponseBody(body, {'url': URL, 'final_url': URL + 'canonical/', 'status': 200, 'content_type': 'text/html; charset=utf-8', 'sha256': hashlib.sha256(body).hexdigest()})
        self.refresh(redirected)
        with self.repo.connection() as db:
            with self.assertRaises(RouteChanged):
                require_record_context(db, current)

    def test_changed_reader_recipe_fences_existing_semantic_membership(self):
        _, contexts = self.section_fixture()
        entry = self.registry.get(self.source)
        entry['definition']['config']['request'] = {'user_agent': 'Dentro isolated changed recipe'}
        self.registry.revise(entry, entry['revision'], 'isolated reader replacement')
        with self.repo.connection() as db:
            with self.assertRaises(RouteChanged):
                require_record_context(db, contexts[0])


class SectionHeadSqliteTest(SectionHeadAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class SectionHeadPostgresTest(SectionHeadAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
