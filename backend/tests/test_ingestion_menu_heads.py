"""Exercise actual menu listing checkpoints and immutable per-leaf currentness."""
import json
import hashlib
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.error import URLError

import test_ingestion_cefet_canary as canary
import test_ingestion_contracts as contracts
from app.ingestion_authority import qualified_definition
from app.ingestion_listing import request_listing
from app.ingestion_record_context import evidence_context, require_record_context
from app.ingestion_routes import RouteChanged
from collectors.http_cache import _ResponseBody
from app.ingestion_storage import encode
from app.ingestion_hierarchy_context import retain_hierarchy_dependencies
from app.ingestion_hierarchy_invalidation import hierarchy_publication_pending


class MenuHeadSqliteTest(canary.CefetCanarySqliteTest):
    def fixture(self):
        canary.CefetCanarySqliteTest.test_actual_validation_worker_acquires_menu_candidates_without_claiming_full_coverage(self)
        artifact, pages = self.archives()
        root = artifact['requests'][0]['requested_url']
        url = artifact['expected_candidates'][0]['url']
        with self.repo.connection() as db:
            row = next(row for row in db.execute('SELECT record_key,revision,payload FROM discovery_records')
                       if json.loads(row['payload'])['url'] == url)
        context = evidence_context(self.repo, self.source, row['record_key'], row['revision'])
        return root, pages[root], context

    def refresh(self, body):
        definition = qualified_definition(self.registry.get(self.source))
        target = {**definition, 'id': self.source, 'registry_id': self.source}
        request_listing(self.repo, self.source, target, refresh_token=datetime.now(timezone.utc).isoformat())
        with patch('collectors.sources.fetch', return_value=body):
            outcome = self.run_job(['ingestion_listing'])
            if outcome == 'ready':
                outcome = self.run_job(['ingestion_listing'])
        return outcome

    def test_sibling_change_retains_original_leaf_proof_but_own_label_change_revokes(self):
        root, body, context = self.fixture()
        label = context['record']['field_evidence']['menu_row']['label']
        changed_bytes = body.replace(b'Perguntas', b'Questiones')
        unrelated = _ResponseBody(changed_bytes, {**body.http_evidence, 'sha256': hashlib.sha256(changed_bytes).hexdigest()})
        self.refresh(unrelated)
        with self.repo.connection() as db:
            require_record_context(db, context)
        target = context['record']['url'].encode()
        changed_bytes = bytes(body).replace(target, target.rstrip(b'/') + b'-updated/')
        changed = _ResponseBody(changed_bytes, {**body.http_evidence, 'sha256': hashlib.sha256(changed_bytes).hexdigest()})
        self.assertNotEqual(changed, body)
        self.refresh(changed)
        with self.repo.connection() as db:
            with self.assertRaises(RouteChanged):
                require_record_context(db, context)
            current = db.execute('SELECT revision FROM discovery_records WHERE record_key=?', (context['record_key'],)).fetchone()
            self.assertEqual(current['revision'], context['record_revision'] + 1)

    def test_observed_unsupported_menu_withdraws_without_inventing_decoding(self):
        _, _, context = self.fixture()
        workspace = {'id': 'menu-workspace', 'identity_evidence': {'source_id': context['source_id'],
            'record_key': context['record_key'], 'record_revision': context['record_revision']}}
        with self.repo.connection() as db:
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,0)',
                (workspace['id'], workspace['id'], encode(workspace)))
            retain_hierarchy_dependencies(db, context, workspace)
        self.refresh(b'<meta charset="unsupported"><main>maintenance</main>')
        with self.repo.connection() as db:
            head = json.loads(db.execute('SELECT payload FROM ingestion_hierarchy_pages').fetchone()[0])
            self.assertEqual(head['menu_map'], {})
            self.assertNotIn('encoding_evidence', head)
            with self.assertRaises(RouteChanged):
                require_record_context(db, context)
            self.assertTrue(hierarchy_publication_pending(db))

    def test_legacy_menu_proof_is_not_silently_adopted(self):
        from app.ingestion_menu_heads import menu_reference
        _, _, context = self.fixture()
        legacy = json.loads(json.dumps(context['record']))
        del legacy['listing_evidence']['menu_proof']
        del legacy['menu_membership']
        with self.assertRaises(RouteChanged):
            menu_reference(legacy)

    def test_transport_failure_does_not_fabricate_observed_menu_withdrawal(self):
        from app.worker import process_job
        _, _, context = self.fixture()
        with self.repo.connection() as db:
            original = db.execute('SELECT payload FROM ingestion_hierarchy_pages').fetchone()[0]
        definition = qualified_definition(self.registry.get(self.source))
        target = {**definition, 'id': self.source, 'registry_id': self.source}
        request_listing(self.repo, self.source, target, refresh_token=datetime.now(timezone.utc).isoformat())
        job = self.queue.claim(['ingestion_listing'])
        self.assertIsNotNone(job)
        with patch('collectors.sources.fetch', side_effect=URLError('publisher unavailable')):
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'ready')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT payload FROM ingestion_hierarchy_pages').fetchone()[0], original)
            require_record_context(db, context)

    def native_pipeline(self, replacement=None, before_native=None, detail=None):
        import base64
        import gzip
        from pathlib import Path
        from app.worker import process_job
        _, pages = self.archives()
        _, _, context = self.fixture()
        with self.repo.connection() as db:
            queued = dict(db.execute('SELECT * FROM worker_jobs WHERE job_key=?',
                ('admission:' + self.source + ':' + context['record_key'],)).fetchone())
        self.assertTrue(self.queue.promote(queued['job_key'], json.loads(queued['payload'])))
        self.assertEqual(self.run_job(['ingestion_admission']), 'waiting_inspection')
        receipt = json.loads((Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-cefet-opening-canary.json').read_text())
        pdf = gzip.decompress(base64.b64decode(receipt['body']))
        self.assertEqual(hashlib.sha256(pdf).hexdigest(), receipt['sha256'])
        if replacement is not None:
            pdf = replacement
        requested = []
        def network(url, **options):
            requested.append(url)
            return pdf if url == receipt['requested_url'] else detail if detail is not None and url == context['record']['url'] else pages[url]
        with patch('app.ingestion_lead_inspection.fetch', side_effect=network):
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'awaiting_lead_pdf')
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
            if before_native is not None:
                before_native()
            outcome = self.run_job(['ingestion_inspection_cpu'])
        self.assertEqual(requested, [context['record']['url'], receipt['requested_url']])
        with self.repo.connection() as db:
            evidence = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence WHERE record_key=?',
                (context['record_key'],)).fetchone()[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
        return outcome, evidence, context

    def test_original_pdf_proves_its_local_alias_before_any_owned_grant(self):
        from app.worker import process_job
        from app.ingestion_permissions import _current_grant
        outcome, evidence, context = self.native_pipeline()
        self.assertEqual(outcome, 'inspection_verified')
        issuer = evidence['lead_pdf']['identity']['issuer']
        self.assertEqual(issuer['name'], 'CEFET-MG')
        self.assertEqual(issuer['operative_name'], 'Centro Federal de Educação Tecnológica de Minas Gerais')
        self.assertEqual(issuer['same_act_alias']['alias'], 'CEFET-MG')
        held = []
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            if job['payload']['record_key'] == context['record_key']:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'admitted')
                break
            held.append(job)
        else:
            self.fail('Original verified preview did not schedule admission')
        with self.repo.connection() as db:
            grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE active=1').fetchone()
            self.assertIsNotNone(grant)
            self.assertTrue(_current_grant(db, grant, {'ownership': 'container'}))

    def test_supported_native_issuer_confirms_menu_candidate_before_owned_grant(self):
        from test_ingestion_gazette import edition_pdf
        from app.worker import process_job
        from app.ingestion_permissions import _current_grant
        pdf = edition_pdf([['EDITAL GERAL DE CONCURSO PUBLICO N. 2, DE 04 DE SETEMBRO DE 2024',
            'A CEFET-MG, torna publica a realizacao de concurso publico.',
            'Para provimento de cargos efetivos.']])
        outcome, evidence, context = self.native_pipeline(pdf)
        self.assertEqual(outcome, 'inspection_verified')
        self.assertEqual(evidence['lead_pdf']['identity']['notice_id'], '2/2024')
        held = []
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            if job['payload']['record_key'] == context['record_key']:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'admitted')
                break
            held.append(job)
        else:
            self.fail('Verified menu identity did not schedule admission')
        with self.repo.connection() as db:
            grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE active=1').fetchone()
            self.assertIsNotNone(grant)
            self.assertTrue(_current_grant(db, grant, {'ownership': 'container'}))

    def test_preproof_owned_grant_requires_retraction_before_publication(self):
        from app.ingestion_hierarchy_grants import backfill_grant_dependencies, grant_backfill_pending
        from app.ingestion_permissions import _current_grant
        self.test_supported_native_issuer_confirms_menu_candidate_before_owned_grant()
        # Seed the historical pre-policy format after producing a structurally
        # complete grant; this is a migration fixture, not a new authority proof.
        with self.repo.connection() as db:
            grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE active=1').fetchone()
            args = (grant['source_id'], grant['record_key'], grant['record_revision'])
            version = db.execute('SELECT payload FROM discovery_record_versions WHERE source_id=? AND record_key=? AND revision=?', args).fetchone()
            legacy = json.loads(version['payload'])
            del legacy['listing_evidence']['menu_proof']
            del legacy['menu_membership']
            db.execute('UPDATE discovery_record_versions SET payload=? WHERE source_id=? AND record_key=? AND revision=?', (encode(legacy), *args))
            db.execute('UPDATE discovery_records SET payload=? WHERE source_id=? AND record_key=? AND revision=?', (encode(legacy), *args))
            self.assertEqual(db.execute('SELECT record_revision FROM ingestion_hierarchy_grant_checks WHERE grant_id=?',
                (grant['id'],)).fetchone()[0], grant['record_revision'])
            self.assertTrue(grant_backfill_pending(db))
            self.assertFalse(_current_grant(db, grant, {'ownership': 'container'}))
        self.assertEqual(backfill_grant_dependencies(self.repo), 1)
        with self.repo.connection() as db:
            self.assertFalse(grant_backfill_pending(db))
            retained = db.execute('SELECT active,payload FROM ingestion_resource_grants WHERE id=?', (grant['id'],)).fetchone()
            self.assertEqual(retained['active'], 0)
            self.assertEqual(retained['payload'], grant['payload'])
            self.assertTrue(hierarchy_publication_pending(db))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_grant_dependencies WHERE grant_id=?', (grant['id'],)).fetchone()[0], 0)
            generation = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?', (grant['workspace_id'],)).fetchone()[0]
        self.assertEqual(backfill_grant_dependencies(self.repo), 0)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?', (grant['workspace_id'],)).fetchone()[0], generation)

    def test_removed_menu_revokes_owned_grant_and_restored_leaf_reuses_native_proof(self):
        from app.ingestion_permissions import _current_grant
        self.test_supported_native_issuer_confirms_menu_candidate_before_owned_grant()
        artifact, pages = self.archives()
        with self.repo.connection() as db:
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants WHERE active=1').fetchone())
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        self.refresh(b'<main>Publisher observed maintenance</main>')
        with self.repo.connection() as db:
            self.assertFalse(_current_grant(db, grant, {'ownership': 'container'}))
            self.assertTrue(hierarchy_publication_pending(db))
        self.refresh(pages[artifact['requests'][0]['requested_url']])
        with self.repo.connection() as db:
            self.assertTrue(_current_grant(db, grant, {'ownership': 'container'}))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)

    def test_protocol_transition_expands_previous_leaf_inputs_for_cache_retraction(self):
        from app.ingestion_hierarchy_context import retain_hierarchy_page
        from app.ingestion_storage import transaction
        self.test_supported_native_issuer_confirms_menu_candidate_before_owned_grant()
        with self.repo.connection() as db:
            original = dict(db.execute('SELECT * FROM ingestion_hierarchy_pages').fetchone())
        receipt = json.loads(original['payload'])
        for mode in ('institution_sections', 'institution_hierarchy'):
            # Simulate the post-validation listing commit boundary. A section or
            # hierarchy root observing the old menu cannot inherit its leaf map.
            changed = {key: value for key, value in receipt.items() if key not in ('menu_map', 'menu_receipt')}
            if mode == 'institution_sections':
                changed['section_map'] = {}
            else:
                changed['hierarchy_ancestors'] = []
            with transaction(self.repo) as db:
                db.execute('UPDATE ingestion_hierarchy_pages SET payload=?,reader_revision=? WHERE source_id=? AND page_url=?',
                    (original['payload'], original['reader_revision'], original['source_id'], original['page_url']))
                db.execute('DELETE FROM ingestion_hierarchy_invalidations')
                retain_hierarchy_page(db, {'source_id': self.source, 'cycle_generation': 2},
                    {'reader_revision': original['reader_revision'] + 1, 'definition': {'config': {'record_reader': {'mode': mode}}}},
                    {'status': 'blocked', 'search_batch': {'pages': [changed]}})
                self.assertTrue(hierarchy_publication_pending(db), mode)
                self.assertGreater(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_invalidations').fetchone()[0], 0)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class MenuHeadPostgresTest(MenuHeadSqliteTest):
    repository = contracts.IngestionPostgresTest.repository
