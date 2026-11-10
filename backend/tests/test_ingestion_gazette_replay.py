import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_gazette_repair_dispatch import dispatch_gazette_repairs
from app.ingestion_hierarchy_invalidation import hierarchy_publication_pending
from app.ingestion_projection import dispatch_workspace_projections, project_workspace
from app.ingestion_record_context import evidence_context
from app.ingestion_routes import RouteChanged
from app.ingestion_storage import IngestionContention
from app.job_queue import Acknowledged
from test_ingestion_gazette_repair import GazetteRepairAssertions
import test_ingestion_contracts as contracts


class GazetteReplayAssertions:
    prepare = GazetteRepairAssertions.prepare
    run_turn = GazetteRepairAssertions.run_turn
    act = GazetteRepairAssertions.act
    process_page = GazetteRepairAssertions.process_page

    def test_replay_preserves_independent_institution_facts_on_same_workspace(self):
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_facts import extract_page_facts
        from app.ingestion_registry import validate_reader_result
        from app.ingestion_resource_handoffs import materialize_resource
        from app.ingestion_routes import set_route
        from app.ingestion_storage import transaction
        from app.source_registry import SourceRegistry
        from test_ingestion_admission import AdmissionAssertions
        from test_ingestion_employers import EmployerAssertions
        from test_ingestion_gazette import edition_pdf

        self.prepare([self.act(), []])
        gazette_source, gazette_entry = self.source, self.entry
        institution = EmployerAssertions.institution(self)
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            gazette_record = dict(db.execute("SELECT * FROM discovery_records WHERE kind='contest_candidate'").fetchone())
        registry = SourceRegistry(self.repo)
        definition = {**gazette_entry['definition'], 'label': institution['label'], 'url': institution['url'],
                      'role': 'institution', 'path_prefix': '/', 'allowed_hosts': ['institution-one.example.org'],
                      'config': {'items_path': 'items', 'record_mapping': {'id_path': 'id', 'kind': 'contest_candidate', 'end_path': 'end'},
                        'fields': {name: name for name in ('title', 'url', 'institution', 'excerpt', 'published_at', 'original_published_at', 'document_url')}}}
        institution['definition'] = definition
        registry.revise(institution, institution['revision'], 'fixture institution reader')
        self.source, self.entry = institution['id'], registry.get(institution['id'])
        set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'fixture institution'})
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        official = AdmissionAssertions.record(self, institution='Instituto Um',
            url=institution['url'] + 'concursos/one', document_url=institution['url'] + 'opening.pdf')
        record, = AdmissionAssertions.retain(self, official)
        admit_record(self.repo, AdmissionAssertions.job(self, record))
        with self.repo.connection() as db:
            current = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=? AND record_key=?',
                                 (self.source, record['record_key'])).fetchone()[0]
        self.assertEqual(current, gazette_record['workspace_id'])
        body = edition_pdf([['Quadro de cargos e vagas', 'Cargo: Analista de informatica', 'Regime estatutario.',
                             'Local de trabalho: AA.', 'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.']])
        with patch('app.ingestion_downloads.fetch', return_value=body):
            while job := self.queue.claim(['ingestion_fetch']):
                download_owned_resource(self.repo, job)
        while job := self.queue.claim(['ingestion_materialize']):
            materialize_resource(self.repo, job)
        while job := self.queue.claim(['ingestion_reconcile']):
            reconcile_pdf(self.repo, job)
        while job := self.queue.claim(['ingestion_facts']):
            extract_page_facts(self.repo, job)
        from datetime import datetime
        dispatch_workspace_projections(self.repo, {self.source})
        project_workspace(self.repo, self.queue.claim(['ingestion_project']), datetime.fromisoformat('2026-11-09T12:00:00-03:00'))
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        dispatch_gazette_repairs(self.repo, {gazette_source})
        dispatch_workspace_projections(self.repo, {self.source})
        job = self.queue.claim(['ingestion_project'])
        self.assertIsNotNone(job)
        project_workspace(self.repo, job, datetime.fromisoformat('2026-11-09T12:00:00-03:00'))
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (current,)).fetchone()[0])
            self.assertEqual(payload['identity_evidence']['source_id'], self.source)
            self.assertTrue(payload['facts']['roles'])
            self.assertEqual(payload['catalog_decision']['inclusion'], 'active')

    def test_existing_act_waits_for_real_reprojection_before_replay(self):
        self.prepare([self.act(), []])
        from app.ingestion_routes import set_route
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.assertEqual(self.run_turn()[1], 'partial')
        self.assertEqual(admit_record(self.repo, self.queue.claim(['ingestion_admission'])), Acknowledged('admitted'))
        with self.repo.connection() as db:
            record = db.execute("SELECT record_key,revision,workspace_id FROM discovery_records WHERE kind='contest_candidate'").fetchone()
            workspace = record['workspace_id']
            db.execute('INSERT INTO opportunities VALUES (?,?,?)', (workspace, '{}', 'confirmed'))
            db.execute('INSERT INTO catalog_records VALUES (?,1,?,0)', (workspace, '{}'))
        context = evidence_context(self.repo, self.source, record['record_key'], record['revision'])
        self.assertEqual(context['record']['institution'], 'Instituto Um')
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        self.assertEqual(self.process_page(job, 'BEGIN A2 Tribunal Dois\nConcurso publico para provimento de cargos de Analista.\nEdital 02/2026 com requisitos detalhados em documento oficial.\nEND A2'),
                         Acknowledged('repair_ready_for_safe_reindex'))
        dispatch_gazette_repairs(self.repo, {self.source}, limit=1)
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, self.source, record['record_key'], record['revision'])
        with self.repo.connection() as db:
            self.assertTrue(hierarchy_publication_pending(db))
        from app.catalog_projection import publish_catalog
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            snapshot = Path(directory) / 'catalog.json'
            snapshot.write_text('unchanged')
            from app.ingestion_storage import transaction
            from app.ingestion_routes import capture_routes
            with transaction(self.repo) as db:
                fence = capture_routes(db, ['catalog-publication'], 'v2')
            self.queue.enqueue('catalog_publish', 'fixture-publisher', {'_ingestion_fence': fence})
            publisher = self.queue.claim(['catalog_publish'])
            self.assertEqual(publish_catalog(self.repo, publisher, str(snapshot)),
                             {'publication_pending': 'hierarchy_invalidations'})
            self.assertEqual(snapshot.read_text(), 'unchanged')
        with self.repo.connection() as db:
            event = db.execute('SELECT state FROM gazette_replay_events WHERE index_id=?', (self.index,)).fetchone()
            self.assertEqual(event['state'], 'waiting')
            target = db.execute('SELECT target_generation FROM gazette_replay_projection_targets WHERE index_id=? AND workspace_id=?',
                                (self.index, workspace)).fetchone()
            self.assertIsNotNone(target)
        dispatch_gazette_repairs(self.repo, {self.source}, limit=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM gazette_replay_events').fetchone()[0], 'waiting')
            self.assertTrue(hierarchy_publication_pending(db))
        dispatch_workspace_projections(self.repo, {self.source})
        projection = self.queue.claim(['ingestion_project'])
        self.assertIsNotNone(projection)
        self.assertEqual(project_workspace(self.repo, projection), Acknowledged('workspace_projected'))
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0])
            self.assertEqual(payload['catalog_decision']['inclusion'], 'preliminary')
            self.assertEqual(payload['catalog_decision']['reason'], 'official_identity_evidence_unavailable')
            catalog = db.execute('SELECT payload FROM catalog_records WHERE opportunity_id=?', (workspace,)).fetchone()
            self.assertIsNotNone(catalog)
            self.assertIsNone(catalog['payload'])
            self.assertEqual(db.execute('SELECT category FROM opportunities WHERE id=?', (workspace,)).fetchone()[0], 'review')
            self.assertTrue(hierarchy_publication_pending(db))
        dispatch_gazette_repairs(self.repo, {self.source}, limit=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM gazette_replay_events').fetchone()[0], 'complete')
            self.assertFalse(hierarchy_publication_pending(db))
        self.assertEqual(self.run_turn()[1], 'complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0], 1)
            self.assertGreater(db.execute('SELECT COUNT(*) FROM gazette_index_contexts WHERE index_id=?', (self.index,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM discovery_records WHERE kind='contest_candidate'").fetchone()[0], 2)
        evidence_context(self.repo, self.source, record['record_key'], record['revision'])
        # Identical act bytes do not create a new discovery revision, but an identity
        # previously retracted while the generation changed must be projected again.
        while admission := self.queue.claim(['ingestion_admission']):
            admit_record(self.repo, admission)
        dispatch_workspace_projections(self.repo, {self.source})
        self.assertEqual(project_workspace(self.repo, self.queue.claim(['ingestion_project'])), Acknowledged('workspace_projected'))
        while job := self.queue.claim(['ingestion_project']):
            project_workspace(self.repo, job)
        with self.repo.connection() as db:
            refreshed = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0])
            self.assertNotEqual(refreshed['catalog_decision']['reason'], 'official_identity_evidence_unavailable')

    def test_old_record_revision_is_scanned_after_current_record_changes(self):
        self.prepare([self.act(), []])
        from app.ingestion_routes import set_route
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            record = db.execute("SELECT * FROM discovery_records WHERE kind='contest_candidate'").fetchone()
            changed = json.loads(record['payload'])
            changed['unit_locator']['resource_key'] = 'different-current-resource'
            encoded = json.dumps(changed)
            db.execute('INSERT INTO discovery_record_versions VALUES (?,?,?,?,?)',
                       (self.source, record['record_key'], 2, encoded, 0))
            db.execute('UPDATE discovery_records SET revision=2,payload=? WHERE source_id=? AND record_key=?',
                       (encoded, self.source, record['record_key']))
            # Isolate the record-link path from the independent grant-based scan.
            db.execute("UPDATE ingestion_resource_grants SET source_id='another_source' WHERE workspace_id=?", (record['workspace_id'],))
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        dispatch_gazette_repairs(self.repo, {self.source})
        with self.repo.connection() as db:
            target = db.execute('SELECT target_generation FROM gazette_replay_projection_targets WHERE index_id=? AND workspace_id=?',
                                (self.index, record['workspace_id'])).fetchone()
            self.assertIsNotNone(target)
            self.assertTrue(hierarchy_publication_pending(db))

    def test_multiple_indexes_fence_old_evidence_and_replay_as_a_group(self):
        from app.ingestion_gazette import register_edition
        from app.ingestion_gazette_replay import start_eligible_replay
        from app.ingestion_routes import set_route
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        other = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'other:partition')
        self.assertNotEqual(other, self.index)
        self.run_turn(other)
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        self.process_page(job, 'This recovered official page has enough readable text for validation.')
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_events').fetchone()[0], 1)
            payload = json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()[0])
            self.assertEqual(payload['generation'], 2)
            peer = json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (other,)).fetchone()[0])
            self.assertEqual((peer['generation'], peer['repair_group_owner']), (2, self.index))
            record = db.execute("SELECT record_key,revision FROM discovery_records WHERE kind='contest_candidate'").fetchone()
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, self.source, record['record_key'], record['revision'])
        from app.ingestion_gazette_replay import advance_replay
        from app.ingestion_projection import dispatch_workspace_projections
        advance_replay(self.repo, self.index)
        dispatch_workspace_projections(self.repo, {self.source})
        project_workspace(self.repo, self.queue.claim(['ingestion_project']))
        self.assertTrue(advance_replay(self.repo, self.index))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM gazette_indexing WHERE id=?', (other,)).fetchone()[0], 'ready')
        self.assertEqual(self.run_turn()[1], 'complete')
        self.assertEqual(self.run_turn(other)[1], 'complete')
        self.assertIsNotNone(evidence_context(self.repo, self.source, record['record_key'], record['revision']))

    def test_incompatible_peer_defers_without_fencing_any_act(self):
        from app.ingestion_gazette import register_edition
        from app.ingestion_gazette_replay import start_eligible_replay
        from app.ingestion_routes import set_route
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        other = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'other:partition')
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        self.assertFalse(start_eligible_replay(self.repo, self.index))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_events').fetchone()[0], 0)
            root = json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()[0])
            peer = json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (other,)).fetchone()[0])
            self.assertEqual((root['generation'], peer['generation']), (1, 1))
            self.assertEqual(root['waiting_reason'], 'gazette_replay_peer_not_ready')
        self.run_turn(other)
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        with self.repo.connection() as db:
            root = json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()[0])
            self.assertNotIn('waiting_reason', root)

    def test_group_over_transaction_limit_fences_before_bounded_staging(self):
        from app.ingestion_gazette import register_edition
        from app.ingestion_gazette_replay import start_eligible_replay
        from app.ingestion_routes import set_route
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            record = dict(db.execute("SELECT record_key,revision FROM discovery_records WHERE kind='contest_candidate'").fetchone())
        for number in range(32):
            peer = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1,
                                    'fixture:partition:' + str(number))
            with self.repo.connection() as db:
                row = db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (peer,)).fetchone()
                payload = json.loads(row['payload'])
                payload['cursor'] = None
                db.execute("UPDATE gazette_indexing SET state='complete',payload=? WHERE id=?", (json.dumps(payload), peer))
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, self.source, record['record_key'], record['revision'])
        with self.repo.connection() as db:
            rows = db.execute('SELECT payload FROM gazette_indexing ORDER BY id').fetchall()
            self.assertEqual(len(rows), 33)
            self.assertEqual(sum(json.loads(row['payload'])['generation'] == 2 for row in rows), 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_events').fetchone()[0], 1)
            owner = json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()[0])
            self.assertEqual(owner['generation'], 2)

    def test_empty_index_cannot_replay_around_peer_with_existing_act(self):
        from app.ingestion_gazette import register_edition
        from app.ingestion_routes import set_route
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        other = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'other:partition')
        self.run_turn(other)
        # Fixture simulates one partial partition without derived acts and another
        # partition whose same raw edition already produced official evidence.
        with self.repo.connection() as db:
            db.execute('DELETE FROM gazette_index_acts WHERE index_id=?', (self.index,))
            record = dict(db.execute("SELECT record_key,revision FROM discovery_records WHERE kind='contest_candidate'").fetchone())
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        with self.repo.connection() as db:
            root = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            self.assertEqual((root['state'], json.loads(root['payload'])['generation']), ('partial', 1))
        from app.ingestion_gazette_replay import start_eligible_replay
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, self.source, record['record_key'], record['revision'])

    def test_empty_index_waits_for_unfinished_peer_even_before_acts_exist(self):
        from app.ingestion_gazette import register_edition
        from app.ingestion_gazette_replay import start_eligible_replay
        from app.ingestion_routes import set_route
        self.prepare([[]])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        other = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'other:partition')
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_acts').fetchone()[0], 0)
            root = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            self.assertEqual((root['state'], json.loads(root['payload'])['generation']), ('partial', 1))
        self.assertFalse(start_eligible_replay(self.repo, self.index))
        self.assertEqual(self.run_turn(other)[1], 'complete')
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        with self.repo.connection() as db:
            for key in (self.index, other):
                self.assertEqual(json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (key,)).fetchone()[0])['generation'], 2)

    def test_new_peer_after_empty_shortcut_reuses_recovered_current_pages(self):
        from app.ingestion_gazette import register_edition
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            self.assertEqual((row['state'], json.loads(row['payload'])['generation']), ('ready', 2))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_acts').fetchone()[0], 0)
        other = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'other:partition')
        self.assertEqual(self.run_turn()[1], 'complete')
        self.assertEqual(self.run_turn(other)[1], 'complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_acts').fetchone()[0], 0)

    def test_group_source_revocation_retracts_both_indexes_before_recovery(self):
        from app.ingestion_gazette import register_edition
        from app.ingestion_gazette_replay import start_eligible_replay
        from app.ingestion_routes import set_route
        from app.source_registry import SourceRegistry
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        other = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'other:partition')
        self.run_turn(other)
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        entry = SourceRegistry(self.repo).get(self.source)
        entry['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(entry, entry['revision'], 'fixture revocation')
        dispatch_gazette_repairs(self.repo, set())
        dispatch_workspace_projections(self.repo, set())
        self.assertEqual(project_workspace(self.repo, self.queue.claim(['ingestion_project'])), Acknowledged('workspace_projected'))
        dispatch_gazette_repairs(self.repo, set())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM gazette_replay_events').fetchone()[0], 'complete')
            for key in (self.index, other):
                row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (key,)).fetchone()
                self.assertEqual((row['state'], json.loads(row['payload'])['waiting_reason']),
                                 ('partial', 'gazette_replay_input_changed'))
        entry = SourceRegistry(self.repo).get(self.source)
        entry['authority_status'] = 'approved'
        SourceRegistry(self.repo).revise(entry, entry['revision'], 'fixture reapproval')
        register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'history:fixture')
        self.assertEqual(self.run_turn()[1], 'complete')
        register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'other:partition')
        with self.repo.connection() as db:
            peer = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (other,)).fetchone()
            self.assertEqual((peer['state'], json.loads(peer['payload'])['generation']), ('ready', 3))

    def test_changed_listing_waits_for_retraction_before_reindexing_new_input(self):
        import hashlib
        from app.ingestion_discovery import retain_record
        from app.ingestion_gazette import register_edition
        from app.ingestion_routes import set_route
        from app.ingestion_storage import transaction
        from collectors.protocols import parse_json
        from collectors.registry import validate_source
        from collectors.sources import archive_response
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        dispatch_gazette_repairs(self.repo, {self.source})
        body = json.dumps({'items': [{'id': 'edition-native-1', 'title': 'Edicao alterada',
            'url': self.record['url'], 'date': '2026-11-03'}], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('gazette_listing', body, digest)
        rows, _ = parse_json(body, validate_source(self.entry['definition']), self.entry['definition']['url'])
        record = {**rows[0], 'listing_evidence': {'url': self.entry['definition']['url'], 'sha256': digest, 'archive_key': archive}}
        with transaction(self.repo) as db:
            retain_record(db, self.source, record)
        with self.assertRaisesRegex(IngestionContention, 'reconcil'):
            register_edition(self.repo, self.source, record['record_key'], self.resource, 1, 'history:fixture')
        dispatch_gazette_repairs(self.repo, set())
        dispatch_workspace_projections(self.repo, set())
        self.assertEqual(project_workspace(self.repo, self.queue.claim(['ingestion_project'])), Acknowledged('workspace_projected'))
        dispatch_gazette_repairs(self.repo, set())
        self.assertEqual(register_edition(self.repo, self.source, record['record_key'], self.resource, 1, 'history:fixture'), self.index)
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            self.assertEqual((row['state'], json.loads(row['payload'])['generation']), ('ready', 3))
            self.assertEqual(json.loads(row['payload'])['edition_date'], '2026-11-03')

    def test_missing_publication_owner_does_not_start_generation(self):
        self.prepare([self.act(), []])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            self.assertEqual((row['state'], json.loads(row['payload'])['generation']), ('partial', 1))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_events').fetchone()[0], 0)

    def test_pending_retraction_survives_restart_and_account_scope_removal(self):
        self.prepare([self.act(), []])
        from app.ingestion_routes import set_route
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        self.assertEqual(admit_record(self.repo, self.queue.claim(['ingestion_admission'])), Acknowledged('admitted'))
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        dispatch_gazette_repairs(self.repo, {self.source})
        self.repo = type(self.repo)(getattr(self.repo, 'database_url', None) or self.repo.path)
        dispatch_gazette_repairs(self.repo, set())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM gazette_replay_events').fetchone()[0], 'waiting')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_projection_targets').fetchone()[0], 1)
            self.assertTrue(hierarchy_publication_pending(db))
            db.execute('UPDATE ingestion_projection_requests SET applied_generation=desired_generation')
        dispatch_gazette_repairs(self.repo, set())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM gazette_replay_events').fetchone()[0], 'complete')
            self.assertEqual(db.execute('SELECT state FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()[0], 'ready')
            self.assertFalse(hierarchy_publication_pending(db))

    def test_revoked_authority_retracts_before_releasing_publication_without_replay(self):
        from app.source_registry import SourceRegistry
        from app.ingestion_routes import set_route
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        dispatch_gazette_repairs(self.repo, {self.source})
        entry = SourceRegistry(self.repo).get(self.source)
        entry['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(entry, entry['revision'], 'fixture revocation')
        dispatch_gazette_repairs(self.repo, set())
        with self.repo.connection() as db:
            event = db.execute('SELECT * FROM gazette_replay_events').fetchone()
            self.assertEqual(event['replay_allowed'], 0)
            self.assertTrue(hierarchy_publication_pending(db))
        dispatch_workspace_projections(self.repo, set())
        self.assertIsNotNone(job := self.queue.claim(['ingestion_project']))
        self.assertEqual(project_workspace(self.repo, job), Acknowledged('workspace_projected'))
        dispatch_gazette_repairs(self.repo, set())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM gazette_replay_events').fetchone()[0], 'complete')
            index = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            self.assertEqual(index['state'], 'partial')
            self.assertEqual(json.loads(index['payload'])['waiting_reason'], 'gazette_replay_input_changed')
            self.assertFalse(hierarchy_publication_pending(db))
        entry = SourceRegistry(self.repo).get(self.source)
        entry['authority_status'] = 'approved'
        SourceRegistry(self.repo).revise(entry, entry['revision'], 'fixture reapproval')
        from app.ingestion_gazette import register_edition
        self.assertEqual(register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'history:fixture'), self.index)
        with self.repo.connection() as db:
            resumed = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            self.assertEqual((resumed['state'], json.loads(resumed['payload'])['generation']), ('ready', 3))

    def test_resumed_owner_epochs_redirty_before_releasing_publication(self):
        from app.ingestion_routes import set_route
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        dispatch_gazette_repairs(self.repo, {self.source})
        with self.repo.connection() as db:
            old = db.execute('SELECT * FROM gazette_replay_projection_targets').fetchone()
            db.execute('UPDATE ingestion_projection_requests SET applied_generation=desired_generation')
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'cutover'})
        set_route(self.repo, 'catalog-publication', 'paused', 1, {'reason': 'cutover'})
        dispatch_gazette_repairs(self.repo, set())
        with self.repo.connection() as db:
            self.assertTrue(hierarchy_publication_pending(db))
        set_route(self.repo, 'source:' + self.source, 'v2', 2, {'reason': 'restore'})
        set_route(self.repo, 'catalog-publication', 'v2', 2, {'reason': 'restore'})
        dispatch_gazette_repairs(self.repo, set())
        with self.repo.connection() as db:
            event = db.execute('SELECT * FROM gazette_replay_events').fetchone()
            target = db.execute('SELECT * FROM gazette_replay_projection_targets').fetchone()
            self.assertEqual((event['round'], event['replay_allowed']), (2, 0))
            self.assertGreater(target['target_generation'], old['target_generation'])
            self.assertTrue(hierarchy_publication_pending(db))
            db.execute('UPDATE ingestion_projection_requests SET applied_generation=desired_generation')
        dispatch_gazette_repairs(self.repo, set())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM gazette_replay_events').fetchone()[0], 'complete')
            self.assertEqual(db.execute('SELECT state FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()[0], 'partial')
            self.assertFalse(hierarchy_publication_pending(db))

    def test_revoked_route_does_not_release_publication_barrier(self):
        from app.ingestion_routes import set_route
        self.prepare([self.act(), []])
        from app.ingestion_routes import set_route
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        dispatch_gazette_repairs(self.repo, {self.source})
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'pause for fixture'})
        dispatch_gazette_repairs(self.repo, set())
        with self.repo.connection() as db:
            self.assertIn(db.execute('SELECT state FROM gazette_replay_events').fetchone()[0], ('scanning', 'waiting'))
            self.assertTrue(hierarchy_publication_pending(db))


class GazetteReplaySqliteTest(GazetteReplayAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository

    def setUp(self):
        contracts.IngestionContractsTest.setUp(self)
        setting = patch.dict(os.environ, {'DENTRO_INCREMENTAL_CATALOG': '1'})
        setting.start()
        self.addCleanup(setting.stop)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class GazetteReplayPostgresTest(GazetteReplaySqliteTest):
    repository = contracts.IngestionPostgresTest.repository

    def test_group_finish_rechecks_concurrently_changed_peer_under_lock(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app.ingestion_gazette import register_edition
        from app.ingestion_gazette_replay import advance_replay, start_eligible_replay
        from app.ingestion_routes import set_route
        from app.ingestion_storage import transaction
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        other = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'other:partition')
        self.run_turn(other)
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        advance_replay(self.repo, self.index)
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_projection_requests SET applied_generation=desired_generation')
        locked, release, done = Event(), Event(), Event()
        def change_peer():
            with transaction(self.repo) as db:
                row = db.execute('SELECT payload FROM gazette_indexing WHERE id=? FOR UPDATE', (other,)).fetchone()
                payload = json.loads(row['payload'])
                payload['generation'] += 1
                db.execute('UPDATE gazette_indexing SET payload=? WHERE id=?', (json.dumps(payload), other))
                locked.set()
                if not release.wait(8):
                    raise AssertionError('Timed out waiting to release peer')
        def finish():
            try:
                return advance_replay(self.repo, self.index)
            finally:
                done.set()
        with ThreadPoolExecutor(max_workers=2) as pool:
            holder = pool.submit(change_peer)
            self.assertTrue(locked.wait(8))
            finisher = pool.submit(finish)
            try:
                self.assertFalse(done.wait(1), 'Replay skipped the locked peer')
            finally:
                release.set()
            holder.result(timeout=8)
            with self.assertRaisesRegex(RouteChanged, 'group changed'):
                finisher.result(timeout=8)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM gazette_replay_events WHERE index_id=?', (self.index,)).fetchone()[0], 'waiting')

    def test_second_index_registration_cannot_race_replay_start(self):
        import hashlib
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app.ingestion_discovery import retain_record
        from app.ingestion_gazette import register_edition
        from app.ingestion_gazette_replay import begin_replay, start_eligible_replay
        from app.ingestion_routes import set_route
        from app.ingestion_storage import transaction
        from collectors.protocols import parse_json
        from collectors.registry import validate_source
        from collectors.sources import archive_response
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        body = json.dumps({'items': [{'id': 'another-native-id', 'title': 'Outra listagem',
            'url': self.record['url'], 'date': '2026-11-04'}], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('gazette_listing', body, digest)
        rows, _ = parse_json(body, validate_source(self.entry['definition']), self.entry['definition']['url'])
        other = {**rows[0], 'listing_evidence': {'url': self.entry['definition']['url'], 'sha256': digest, 'archive_key': archive}}
        with transaction(self.repo) as db:
            retain_record(db, self.source, other)
        entered, release, finished = Event(), Event(), Event()
        def pause(*args):
            entered.set()
            if not release.wait(8):
                raise AssertionError('Timed out waiting for concurrent registration')
            return begin_replay(*args)
        def register():
            entered.wait(8)
            try:
                return register_edition(self.repo, self.source, other['record_key'], self.resource, 1, 'other:partition')
            finally:
                finished.set()
        with patch('app.ingestion_gazette_replay.begin_replay', side_effect=pause), ThreadPoolExecutor(max_workers=2) as pool:
            starter, concurrent = pool.submit(start_eligible_replay, self.repo, self.index), pool.submit(register)
            self.assertTrue(entered.wait(8))
            try:
                self.assertFalse(finished.wait(1), 'Registration bypassed the resource lock')
            finally:
                release.set()
            self.assertTrue(starter.result(timeout=8))
            with self.assertRaises(IngestionContention):
                concurrent.result(timeout=8)

    def test_inflight_act_admission_fences_generation_change(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app.ingestion_record_context import require_record_context
        from app.ingestion_storage import transaction
        self.prepare([self.act(), []])
        from app.ingestion_routes import set_route
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        with self.repo.connection() as db:
            record = db.execute("SELECT record_key,revision FROM discovery_records WHERE kind='contest_candidate'").fetchone()
        context = evidence_context(self.repo, self.source, record['record_key'], record['revision'])
        claimed = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        entered, release, finished = Event(), Event(), Event()
        def hold_act():
            with transaction(self.repo) as db:
                require_record_context(db, context)
                entered.set()
                if not release.wait(8):
                    raise AssertionError('Timed out waiting for concurrent repair')
        def repair():
            entered.wait(8)
            result = self.process_page(claimed, 'This recovered official page has enough readable text for validation.')
            dispatch_gazette_repairs(self.repo, {self.source})
            finished.set()
            return result
        with ThreadPoolExecutor(max_workers=2) as pool:
            holder, worker = pool.submit(hold_act), pool.submit(repair)
            self.assertTrue(entered.wait(8))
            try:
                self.assertFalse(finished.wait(1), 'Replay generation changed before old evidence transaction ended')
            finally:
                release.set()
            holder.result(timeout=8)
            self.assertEqual(worker.result(timeout=8), Acknowledged('repair_ready_for_safe_reindex'))
