import hashlib
import io
import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import subprocess
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from app.document_quality import POLICY_VERSION
from app.ingestion_discovery import retain_record
from app.ingestion_admission import admit_record
from app.ingestion_gazette import advance_edition, register_edition, schedule_edition
from app.ingestion_registry import validate_reader_result
from app.ingestion_resources import register_resource, record_version
from app.ingestion_routes import set_route, RouteChanged, capture_routes
from app.ingestion_storage import transaction
from app.job_queue import Acknowledged, JobQueue
from app.ingestion_authority import publisher_scope
from app.source_registry import SourceRegistry
from collectors.protocols import parse_json
from collectors.registry import validate_source
from collectors.sources import archive_response
from platform_fixtures import seed_registry
import test_ingestion_contracts as contracts


def edition_pdf(pages):
    writer = PdfWriter()
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    font_ref = writer._add_object(font)
    for lines in pages:
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font_ref})})
        text = ['BT /F1 10 Tf 40 750 Td']
        for line in lines:
            literal = line.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
            text.append(f'({literal}) Tj 0 -14 Td')
        text.append('ET')
        stream = DecodedStreamObject()
        stream.set_data('\n'.join(text).encode('latin-1'))
        page[NameObject('/Contents')] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class GazetteAssertions:
    def prepare(self, pages, date='2026-11-04', date_pattern=None, boundary=None, pdf_transform=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder.name + '/archive'})
        environment.start()
        self.addCleanup(environment.stop)
        seed = seed_registry(self.repo, folder.name)
        self.source = seed['id']
        set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'isolated gazette fixture'})
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.source)
        entry['url'] = 'https://publisher.example.org/'
        entry['authority_status'] = 'approved'
        entry['authority_review'] = {'reviewer_id': 1, 'evidence_url': entry['url'], 'verified_namespace': entry['url'],
                                     'verified_scope': publisher_scope(entry)}
        entry['definition']['adapter'] = 'json'
        entry['definition']['config'] = {'fields': {'title': 'title', 'url': 'url', 'published_at': 'date'},
            'items_path': 'items', 'record_mapping': {'id_path': 'id', 'kind': 'publication', 'end_path': 'end'},
            'act_boundary': {'start_pattern': r'^BEGIN (?P<id>[A-Z0-9]+) (?P<issuer>[^\n]+)$', 'end_pattern': r'END (?P<id>[A-Z0-9]+)'}}
        if boundary is not None:
            entry['definition']['config']['act_boundary'] = boundary
        if date_pattern is not None:
            entry['definition']['config']['document'] = {'edition_date_pattern': date_pattern}
        registry.revise(entry, entry['revision'], 'verified gazette fixture')
        self.entry = registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        listing = json.dumps({'items': [{'id': 'edition-native-1', 'title': 'Edicao oficial',
                                        'url': 'https://publisher.example.org/edition.pdf', 'date': date}], 'end': True}).encode()
        listing_digest = hashlib.sha256(listing).hexdigest()
        archive = archive_response('gazette_listing', listing, listing_digest)
        rows, _ = parse_json(listing, validate_source(entry['definition']), entry['definition']['url'])
        self.record = {**rows[0], 'listing_evidence': {'url': entry['definition']['url'], 'sha256': listing_digest, 'archive_key': archive}}
        with transaction(self.repo) as db:
            retain_record(db, self.source, self.record)
        body = edition_pdf(pages)
        if pdf_transform is not None:
            body = pdf_transform(body)
        digest = hashlib.sha256(body).hexdigest()
        key = archive_response('gazette_fixture', body, digest)
        resource = register_resource(self.repo, self.source, self.record['url'])
        record_version(self.repo, resource, {'url': self.record['url'], 'sha256': digest, 'archive_key': key, 'media_type': 'application/pdf'})
        self.resource = resource
        self.index = register_edition(self.repo, self.source, self.record['record_key'], resource, 1, 'history:fixture')

    def run_turn(self, index=None):
        key = self.index if index is None else index
        schedule_edition(self.repo, key)
        job = self.queue.claim(['ingestion_gazette'])
        self.assertIsNotNone(job)
        result = advance_edition(self.repo, job)
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (key,)).fetchone()
        return result, row['state'], json.loads(row['payload'])

    def act(self, number='A1', issuer='Instituto Um'):
        return [f'BEGIN {number} {issuer}', 'Concurso publico para provimento de cargos de Analista.',
                'Edital 01/2026 com requisitos detalhados em documento oficial.', f'END {number}']

    def test_act_after_page_eight_is_found_without_whole_edition_workspace(self):
        irrelevant = ['BEGIN X1 Instituicao Administrativa',
                      'Texto administrativo suficientemente comprido para leitura nativa segura.', 'END X1']
        pages = [[line.replace('X1', f'X{number}') for line in irrelevant] for number in range(1, 9)] + [self.act()]
        self.prepare(pages)
        _, state, first = self.run_turn()
        self.assertEqual(state, 'ready')
        self.assertEqual(first['cursor'], 9)
        _, state, final = self.run_turn()
        self.assertEqual(state, 'complete')
        self.assertIsNone(final['cursor'])
        with self.repo.connection() as db:
            records = db.execute("SELECT payload FROM discovery_records WHERE kind='contest_candidate'").fetchall()
            self.assertEqual(len(records), 1)
            act = json.loads(records[0]['payload'])
            self.assertEqual(act['unit_locator']['start']['page'], 9)
            self.assertTrue(act['boundary_evidence']['confirmed'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_record_observations').fetchone()[0], 1)

    def test_two_issuers_keep_separate_acts_and_unreadable_page_keeps_gap(self):
        self.prepare([self.act('A1', 'Instituto Um'), [], self.act('A2', 'Tribunal Dois')])
        _, state, payload = self.run_turn()
        self.assertEqual(state, 'partial')
        self.assertEqual(payload['gaps'], 1)
        with self.repo.connection() as db:
            rows = db.execute("SELECT payload FROM discovery_records WHERE kind='contest_candidate'").fetchall()
        self.assertEqual({json.loads(row['payload'])['institution'] for row in rows}, {'Instituto Um', 'Tribunal Dois'})

    def test_new_repository_process_resumes_page_cursor(self):
        self.prepare([self.act('A' + str(index)) for index in range(9)])
        self.assertEqual(self.run_turn()[2]['cursor'], 9)
        self.repo = type(self.repo)(getattr(self.repo, 'database_url', None) or self.repo.path)
        self.queue = JobQueue(self.repo)
        _, state, payload = self.run_turn()
        self.assertEqual(state, 'complete')
        self.assertIsNone(payload['cursor'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_pages').fetchone()[0], 9)

    def test_two_acts_share_bytes_but_create_separate_owned_units_and_workspaces(self):
        self.prepare([self.act('A1', 'Instituto Um') + self.act('A2', 'Tribunal Dois')])
        self.run_turn()
        with transaction(self.repo) as db:
            records = db.execute("SELECT record_key,revision FROM discovery_records WHERE kind='contest_candidate'").fetchall()
        for _ in records:
            admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            associations = db.execute('SELECT workspace_id,resource_key,unit_key FROM contest_resources').fetchall()
            self.assertEqual(len({row['workspace_id'] for row in associations}), 2)
            self.assertEqual({row['resource_key'] for row in associations}, {self.resource})
            self.assertEqual(len({row['unit_key'] for row in associations}), 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 0)

    def test_unknown_edition_date_does_not_certify_period_coverage(self):
        self.prepare([self.act()] * 9, date=None)
        _, state, payload = self.run_turn()
        self.assertEqual(state, 'partial')
        self.assertIsNone(payload['edition_date'])
        self.assertEqual(payload['cursor'], 2)
        self.assertEqual(payload['waiting_reason'], 'edition_date_unresolved')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_pages').fetchone()[0], 1)

    def test_literal_masthead_date_allows_continuation_after_a_bounded_preview(self):
        first = ['Edicao oficial 04/11/2026'] + self.act('A1')
        self.prepare([first, self.act('A2')], date=None, date_pattern=r'^Edicao oficial (?P<date>\d{2}/\d{2}/\d{4})$')
        _, state, payload = self.run_turn()
        self.assertEqual(state, 'ready')
        self.assertEqual(payload['edition_date'], '2026-11-04')
        self.assertEqual(payload['edition_date_evidence']['page'], 1)
        self.assertEqual(self.run_turn()[1], 'complete')

    def test_known_old_edition_does_not_start_indexing(self):
        self.prepare([self.act()], date='2020-01-01')
        self.assertIsNone(self.index)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_indexing').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT outcome FROM discovery_records').fetchone()[0], 'outside_window')

    def test_act_boundary_continues_across_page_batch_turns(self):
        irrelevant = ['Texto administrativo suficientemente comprido sem selecao ou referencia a cargos.']
        self.prepare([irrelevant] * 7 + [self.act()[:-1], ['Continuacao do ato publicado oficialmente.', 'END A1']])
        _, state, first = self.run_turn()
        self.assertEqual(state, 'ready')
        self.assertEqual(first['act_cursor']['open']['native_id'], 'A1')
        self.assertEqual(self.run_turn()[1], 'complete')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM discovery_records WHERE kind='contest_candidate'").fetchone()
        locator = json.loads(row['payload'])['unit_locator']
        self.assertEqual((locator['start']['page'], locator['end']['page']), (8, 9))

    def test_multiline_heading_checkpoint_resumes_across_batch(self):
        irrelevant = ['Texto administrativo suficientemente comprido sobre assuntos internos do departamento.']
        boundary = {'start_pattern': r'^BEGIN (?P<id>[A-Z0-9]+) (?P<issuer>[^\n]+)$',
                    'heading_start_pattern': r'^BEGIN ', 'end_pattern': r'END (?P<id>[A-Z0-9]+)'}
        self.prepare([irrelevant] * 7 + [[irrelevant[0], 'BEGIN A1'],
            ['Instituto Um', 'Concurso publico para provimento de cargos de Analista.', 'END A1']], boundary=boundary)
        _, state, first = self.run_turn()
        self.assertEqual(state, 'ready')
        self.assertEqual(first['act_cursor']['heading']['last_page'], 8)
        self.assertIsNone(first['act_cursor']['open'])
        self.assertEqual(self.run_turn()[1], 'complete')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM discovery_records WHERE kind='contest_candidate'").fetchone()
        locator = json.loads(row['payload'])['unit_locator']
        self.assertEqual((locator['start']['page'], locator['end']['page']), (8, 9))

    def test_pending_heading_with_revoked_validation_cannot_commit(self):
        boundary = {'start_pattern': r'^BEGIN (?P<id>[A-Z0-9]+) (?P<issuer>[^\n]+)$',
                    'heading_start_pattern': r'^BEGIN ', 'end_pattern': r'END (?P<id>[A-Z0-9]+)'}
        padding = ['Texto administrativo suficientemente comprido sobre assuntos internos do departamento.']
        self.prepare([padding] * 7 + [padding + ['BEGIN A1'],
            ['Instituto Um', 'Concurso publico para provimento de cargos de Analista.', 'END A1']], boundary=boundary)
        self.run_turn()
        with transaction(self.repo) as db:
            row = db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            payload = json.loads(row['payload'])
            # A previously selected receipt cannot be used after its policy is removed.
            payload['act_cursor']['heading']['lines'][0]['evidence']['decision_id'] = 'removed-selection'
            db.execute('UPDATE gazette_indexing SET payload=? WHERE id=?', (json.dumps(payload), self.index))
        with self.assertRaisesRegex(RouteChanged, 'policy is no longer required'):
            self.run_turn()
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            self.assertEqual(json.loads(row['payload'])['cursor'], 9)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM discovery_records WHERE kind='contest_candidate'").fetchone()[0], 0)

    def test_generic_edital_is_retained_as_unresolved_without_false_concurso_admission(self):
        self.prepare([['BEGIN A1 Instituto Um', 'Edital 01/2026 com regras detalhadas de selecao oficial.', 'END A1']])
        self.assertEqual(self.run_turn()[1], 'complete')
        with self.repo.connection() as db:
            rows = db.execute("SELECT payload FROM discovery_records WHERE kind='unresolved'").fetchall()
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)
        self.assertEqual(len(rows), 1)
        self.assertIn('Edital', json.loads(rows[0]['payload'])['field_evidence']['selection']['literal'])

    def test_changed_listing_metadata_reconciles_without_reextracting_bytes(self):
        self.prepare([self.act()])
        self.run_turn()
        source = validate_source(self.entry['definition'])
        body = json.dumps({'items': [{'id': 'edition-native-1', 'title': 'Edicao oficial',
            'url': self.record['url'], 'date': '2026-11-03'}], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('gazette_listing', body, digest)
        rows, _ = parse_json(body, source, source['url'])
        record = {**rows[0], 'listing_evidence': {'url': source['url'], 'sha256': digest, 'archive_key': archive}}
        with transaction(self.repo) as db:
            retain_record(db, self.source, record)
        changed = register_edition(self.repo, self.source, record['record_key'], self.resource, 1, 'history:fixture')
        self.assertEqual(changed, self.index)
        with patch('subprocess.Popen', side_effect=AssertionError('Native bytes must be reused')):
            _, state, payload = self.run_turn()
        self.assertEqual(state, 'complete')
        self.assertEqual(payload['generation'], 2)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_contexts').fetchone()[0], 1)
            act = db.execute("SELECT payload FROM discovery_records WHERE kind='contest_candidate'").fetchone()
        self.assertEqual(json.loads(act['payload'])['published_at'], '2026-11-03')

    def test_reindex_updates_previously_rejected_page_after_validated_layout(self):
        self.prepare([[], self.act()])
        self.assertEqual(self.run_turn()[1], 'partial')
        with self.repo.connection() as db:
            native = db.execute("SELECT digest,policy_version FROM document_page_versions WHERE page=1 AND stage='native'").fetchone()
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (native['digest'], 1, 'layout', native['policy_version'],
                 json.dumps({'page': 1, 'text': 'Publicacao administrativa de interesse geral destinada aos leitores.'}),
                 json.dumps({'accepted': True, 'stage': 'layout'}), int(time.time())))
        source = validate_source(self.entry['definition'])
        body = json.dumps({'items': [{'id': 'edition-native-1', 'title': 'Edicao oficial',
            'url': self.record['url'], 'date': '2026-11-03'}], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('gazette_listing', body, digest)
        rows, _ = parse_json(body, source, source['url'])
        record = {**rows[0], 'listing_evidence': {'url': source['url'], 'sha256': digest, 'archive_key': archive}}
        with transaction(self.repo) as db:
            retain_record(db, self.source, record)
        self.assertEqual(register_edition(self.repo, self.source, record['record_key'], self.resource, 1, 'history:fixture'), self.index)
        self.assertEqual(self.run_turn()[1], 'complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT accepted FROM gazette_index_pages WHERE index_id=? AND page=1', (self.index,)).fetchone()[0], 1)
            db.execute("UPDATE document_page_versions SET validation=? WHERE digest=? AND page=1 AND stage='layout'",
                       (json.dumps({'accepted': False, 'stage': 'layout'}), native['digest']))
        body = json.dumps({'items': [{'id': 'edition-native-1', 'title': 'Edicao oficial',
            'url': self.record['url'], 'date': '2026-11-02'}], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('gazette_listing', body, digest)
        rows, _ = parse_json(body, source, source['url'])
        record = {**rows[0], 'listing_evidence': {'url': source['url'], 'sha256': digest, 'archive_key': archive}}
        with transaction(self.repo) as db:
            retain_record(db, self.source, record)
        register_edition(self.repo, self.source, record['record_key'], self.resource, 1, 'history:fixture')
        self.assertEqual(self.run_turn()[1], 'partial')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT accepted FROM gazette_index_pages WHERE index_id=? AND page=1', (self.index,)).fetchone()[0], 0)

    def test_superseded_index_generation_cannot_authorize_old_act(self):
        from app.ingestion_permissions import require_resource_permission
        from app.ingestion_record_context import evidence_context
        self.prepare([self.act()])
        self.run_turn()
        with self.repo.connection() as db:
            act = db.execute("SELECT record_key,revision FROM discovery_records WHERE kind='contest_candidate'").fetchone()
        evidence_context(self.repo, self.source, act['record_key'], act['revision'])
        self.assertEqual(admit_record(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'admitted')
        with transaction(self.repo) as db:
            target = json.loads(db.execute('SELECT desired_input FROM contest_resources').fetchone()[0])
            require_resource_permission(db, target)
        source = validate_source(self.entry['definition'])
        body = json.dumps({'items': [{'id': 'edition-native-1', 'title': 'Edicao oficial corrigida',
            'url': self.record['url'], 'date': '2026-11-04'}], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('gazette_listing', body, digest)
        rows, _ = parse_json(body, source, source['url'])
        record = {**rows[0], 'listing_evidence': {'url': source['url'], 'sha256': digest, 'archive_key': archive}}
        with transaction(self.repo) as db:
            retain_record(db, self.source, record)
        register_edition(self.repo, self.source, record['record_key'], self.resource, 1, 'history:fixture')
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, self.source, act['record_key'], act['revision'])
        with transaction(self.repo) as db, self.assertRaises(RouteChanged):
            require_resource_permission(db, target)
        self.assertEqual(self.run_turn()[1], 'complete')
        with self.repo.connection() as db:
            new_act = db.execute("SELECT record_key,revision FROM discovery_records WHERE kind='contest_candidate'").fetchone()
        evidence_context(self.repo, self.source, new_act['record_key'], new_act['revision'])

    def test_same_public_bytes_reuse_page_cache_in_another_partition(self):
        self.prepare([self.act()])
        self.run_turn()
        second = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'current:fixture')
        with patch('subprocess.Popen', side_effect=AssertionError('Native bytes must be reused')):
            _, state, _ = self.run_turn(second)
        self.assertEqual(state, 'complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 1)

    def test_verified_vision_cache_keeps_its_exact_stage_in_gazette_evidence(self):
        self.prepare([self.act()])
        with self.repo.connection() as db:
            document = json.loads(db.execute('SELECT payload FROM resource_versions WHERE resource_key=? AND revision=1',
                                             (self.resource,)).fetchone()[0])
            digest = document['sha256']
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)', (digest, POLICY_VERSION, 1))
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (digest, 1, 'vision', POLICY_VERSION, json.dumps({'page': 1, 'text': '\n'.join(self.act('A2', 'Instituto Dois'))}),
                 json.dumps({'accepted': True, 'stage': 'vision'}), int(time.time())))
        self.assertEqual(self.run_turn()[1], 'complete')
        with self.repo.connection() as db:
            rows = db.execute("SELECT payload FROM discovery_records WHERE kind='contest_candidate'").fetchall()
        self.assertEqual([json.loads(row['payload'])['institution'] for row in rows], ['Instituto Dois'])
        self.assertEqual(json.loads(rows[0]['payload'])['unit_locator']['page_evidence']['1']['stage'], 'vision')

    def test_legacy_cached_pages_without_a_physical_count_remain_bounded(self):
        self.prepare([self.act()])
        self.run_turn()
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_pdf_metadata')
        second = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'legacy:fixture')
        _, state, payload = self.run_turn(second)
        self.assertEqual(state, 'complete')
        self.assertEqual(payload['total_pages'], 1)

    def test_reader_change_reindexes_locators_without_reextracting_native_bytes(self):
        self.prepare([self.act()])
        self.run_turn()
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.source)
        entry['definition']['config']['act_boundary']['start_pattern'] = r'^BEGIN (?P<id>[A-Z0-9]+) (?P<issuer>.+)$'
        registry.revise(entry, entry['revision'], 'corrected boundary reader')
        entry = registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, entry, {'status': 'sample_validated', 'enumeration_verified': True})
        second = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'history:fixture')
        self.assertNotEqual(second, self.index)
        with patch('subprocess.Popen', side_effect=AssertionError('Native bytes must be reused')):
            self.assertEqual(self.run_turn(second)[1], 'complete')

    def test_authority_revoked_during_native_extraction_cannot_commit_acts(self):
        self.prepare([self.act()])
        schedule_edition(self.repo, self.index)
        job = self.queue.claim(['ingestion_gazette'])
        started, release = Event(), Event()
        launch = subprocess.Popen

        def controlled_launch(*arguments, **options):
            process = launch(*arguments, **options)
            started.set()
            if not release.wait(5):
                process.kill()
                raise TimeoutError('test did not release native process')
            return process

        with ThreadPoolExecutor(max_workers=1) as executor, patch('subprocess.Popen', side_effect=controlled_launch):
            future = executor.submit(advance_edition, self.repo, job)
            self.assertTrue(started.wait(5))
            registry = SourceRegistry(self.repo)
            entry = registry.get(self.source)
            entry['authority_status'] = 'rejected'
            registry.revise(entry, entry['revision'], 'revoked during extraction')
            release.set()
            with self.assertRaises(RouteChanged):
                future.result(timeout=5)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_acts').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 0)


    def test_processing_a_saved_edition_is_not_a_new_publisher_check(self):
        self.prepare([self.act()])
        self.run_turn()
        self.assertEqual(self.repo.source_status(), [])


class IngestionGazetteTest(GazetteAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionGazettePostgresTest(GazetteAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_reindex_waits_for_candidate_records_before_locking_shared_bytes(self):
        from app.ingestion_discovery import lock_record_keys
        irrelevant = ['BEGIN OTHER Instituicao Administrativa',
                      'Texto administrativo suficientemente comprido para leitura nativa segura.', 'END OTHER']
        self.prepare([self.act()] + [irrelevant] * 7 + [self.act()])
        self.run_turn()
        with self.repo.connection() as db:
            key = db.execute("SELECT record_key FROM discovery_records WHERE kind='contest_candidate'").fetchone()[0]
        job = self.queue.claim(['ingestion_gazette'])
        self.assertIsNotNone(job)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction(self.repo) as db:
                # This is the same record-before-resource order used by candidate admission.
                lock_record_keys(db, self.source, [key])
                future = pool.submit(advance_edition, self.repo, job)
                deadline = time.monotonic() + 5
                waiting = False
                while time.monotonic() < deadline:
                    if future.done():
                        future.result()
                        self.fail('Index checkpoint bypassed the held candidate record')
                    db.execute('SELECT pg_stat_clear_snapshot()')
                    count = db.execute("""SELECT COUNT(*) FROM pg_stat_activity WHERE pid<>pg_backend_pid()
                        AND wait_event_type='Lock' AND query LIKE ?""", ('%pg_advisory_xact_lock%',)).fetchone()[0]
                    if count:
                        waiting = True
                        break
                    time.sleep(.05)
                self.assertTrue(waiting, 'Index checkpoint did not reach its record-lock boundary')
                db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=? FOR UPDATE NOWAIT',
                           (self.resource,)).fetchone()
            self.assertEqual(future.result(timeout=5), Acknowledged('partial'))
