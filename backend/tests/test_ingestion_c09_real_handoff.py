"""Replay the original CGU institution page and official gazette into its organizer event."""
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from app.ingestion_authority import publisher_scope
from app.ingestion_candidate_jobs import admit_candidate
from app.ingestion_downloads import download_owned_resource
from app.ingestion_registry import validate_reader_result
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_routes import set_route
from app.ingestion_storage import transaction
from app.source_registry import SourceRegistry
from app.worker import process_job
from collectors.browser_client import RenderedBody
from collectors.http_cache import _ResponseBody
from test_ingestion_admission import AdmissionAssertions
from test_ingestion_employers import EmployerAssertions
from test_ingestion_c09_cgu_replay import recent_capture, receipt_url
import test_ingestion_contracts as contracts

ROOT = Path(__file__).resolve().parents[2] / 'docs/verification'
NAME = 'Controladoria-Geral da União'


class RealHandoffAssertions:
    prepare = AdmissionAssertions.prepare
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job
    institution = EmployerAssertions.institution

    def setup_real_sources(self):
        self.prepare(institution=NAME)
        gazette = self.registry.get(self.source)
        gazette.update(kind='gazette', url='https://www.in.gov.br/')
        gazette['definition'].update(url=gazette['url'], allowed_hosts=['www.in.gov.br'], path_prefix='/', role='gazette')
        gazette['definition']['config']['record_mapping']['kind'] = 'publication'
        gazette['definition']['config']['document'] = {'isolated': True, 'html_class': 'texto-dou'}
        gazette['authority_review'].update(verified_scope=publisher_scope(gazette), verified_namespace=gazette['url'], evidence_url=gazette['url'])
        self.registry.revise(gazette, gazette['revision'], 'isolated gazette authority fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        institution = self.institution(name=NAME, native='verified-institution')
        institution.update(url='https://www.gov.br/cgu/', definition={**self.entry['definition'], 'url': 'https://www.gov.br/cgu/',
            'allowed_hosts': ['www.gov.br'], 'path_prefix': '/cgu/', 'role': 'institution'})
        institution['definition']['config'] = {**institution['definition']['config'],
            'record_mapping': {**institution['definition']['config']['record_mapping'], 'kind': 'contest_candidate'},
            'document': {'html_tag': 'main'}}
        institution['authority_review'].update(verified_scope=publisher_scope(institution), verified_namespace=institution['url'], evidence_url=institution['url'])
        self.registry.revise(institution, institution['revision'], 'isolated verified institution fixture')
        institution = self.registry.get(institution['id'])
        with transaction(self.repo) as db:
            validate_reader_result(db, institution, {'status': 'sample_validated', 'enumeration_verified': True})
        set_route(self.repo, 'source:' + institution['id'], 'v2', 0, {'reason': 'isolated test'})
        return institution

    def make_gazette(self):
        captured = json.loads((ROOT / 'ingestion-v2-c09-cgu-gazette.json').read_text())
        raw = gzip.decompress(base64.b64decode(captured['body']))
        self.assertEqual(hashlib.sha256(raw).hexdigest(), captured['sha256'])
        record, = self.retain({'id': 'opening', 'title': 'EDITAL CGU Nº 1, DE 8 DE OUTUBRO DE 2026',
            'url': captured['url'], 'institution': NAME, 'excerpt': 'Concurso público para provimento de cargos.',
            'published_at': '2026-10-09', 'original_published_at': '2026-10-09'})
        self.assertEqual(admit_candidate(self.repo, self.job(record)).outcome, 'admitted')
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id<>?', ('workspace',)).fetchone()[0])
        self.assertEqual(workspace['notice_id'], '1/2026')
        with patch('app.ingestion_downloads.fetch', return_value=raw), patch('app.ingestion_downloads.reserve_publisher'):
            download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        return workspace

    def make_institution_record(self, institution, transform=None):
        self.source, self.entry = institution['id'], institution
        captured = json.loads((ROOT / 'ingestion-v2-cgu-canary.json').read_text())['requests'][0]
        raw = gzip.decompress(base64.b64decode(captured['body']))
        if transform is not None:
            raw = transform(raw)
        page = _ResponseBody(raw, {**captured['http_evidence'], 'sha256': hashlib.sha256(raw).hexdigest()})
        record, = self.retain({'id': 'competitions', 'title': 'Concurso Público', 'url': captured['requested_url'],
            'institution': NAME, 'excerpt': 'Informações do concurso público.', 'published_at': None, 'original_published_at': None})
        self.assertEqual(admit_candidate(self.repo, self.job(record)).outcome, 'waiting_inspection')
        with patch('app.ingestion_inspection.fetch', return_value=page):
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection']), '/unused'), 'awaiting_inspection_cpu')
        return record

    def test_real_institution_gazette_and_auto_event_reach_one_edition(self):
        institution = self.setup_real_sources()
        original = self.make_gazette()
        record = self.make_institution_record(institution)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused'), 'inspection_verified')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/unused'), 'admitted')
        with self.repo.connection() as db:
            linked = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=? AND record_key=?', (self.source, record['record_key'])).fetchone()[0]
        self.assertEqual(linked, original['id'])
        for _ in range(16):
            job = self.queue.claim(['ingestion_container'])
            if job is None:
                break
            process_job(self.repo, self.queue, job, '/unused')
        with self.repo.connection() as db:
            edges = db.execute('SELECT * FROM ingestion_organizer_links').fetchall()
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0]['url'], receipt_url())
        self.assertEqual(edges[0]['workspace_id'], original['id'])
        args = recent_capture()
        page, script, dom, capture = args[1], args[2], args[3], args[6]
        witness = capture['cache_buster']['observed_dependency']
        shell = RenderedBody(b'<html>Application shell</html>', {'url': receipt_url(),
            'denied_dependencies': {'items': [witness], 'truncated': False}})
        def fetch(url, **options):
            if url == receipt_url():
                return page if options.get('headers') else shell
            if url == args[0]['script']['url']:
                return script
            raw = b'other application bundle'
            return _ResponseBody(raw, {'url': url, 'final_url': url, 'status': 200, 'checked_at': 1,
                'sha256': hashlib.sha256(raw).hexdigest(), 'content_type': 'application/javascript'})
        with patch('app.ingestion_organizer_acquisition.fetch', side_effect=fetch), patch(
                'app.ingestion_organizer_event_discovery.render_application_shell', return_value=dom):
            outcome = process_job(self.repo, self.queue, self.queue.claim(['ingestion_organizer_acquire']), '/unused')
        self.assertEqual(outcome, 'organizer_reader_ready')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM registry_sources WHERE " + self.repo._json_field(db, 'payload', 'kind') + "='organizer'").fetchone()
        entry = json.loads(row['payload'])
        self.assertEqual(entry['definition']['config']['record_reader']['mode'], 'auxiliary_event')
        self.assertEqual(entry['protocol_validation']['reason'], 'organizer_exact_event_verified')
        from app.ingestion_organizer_event_dispatch import dispatch_organizer_events
        definition = {**entry['definition'], 'registry_id': entry['id']}
        self.assertEqual(dispatch_organizer_events(self.repo, {}, {}), [])
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT mode FROM ingestion_routes WHERE id=?', ('source:' + entry['id'],)).fetchone())
        selected = {institution['id']: institution['definition']}
        jobs = dispatch_organizer_events(self.repo, selected, {})
        self.assertTrue(jobs)
        self.assertEqual(dispatch_organizer_events(self.repo, selected, {}), [])
        def listing_fetch(url, **options):
            return page if url == receipt_url() else script
        with patch('collectors.sources.fetch', side_effect=listing_fetch), patch(
                'collectors.auxiliary_event_protocol.render_application_shell', return_value=dom):
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_listing']), '/unused'), 'blocked')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/unused'), 'admitted')
        with self.repo.connection() as db:
            grants = db.execute('SELECT workspace_id,payload FROM ingestion_resource_grants WHERE source_id=?', (entry['id'],)).fetchall()
        self.assertEqual(len(grants), 5)
        self.assertEqual({row['workspace_id'] for row in grants}, {original['id']})
        from app.ingestion_permissions import require_resource_permission
        from app.ingestion_routes import RouteChanged
        with self.repo.connection() as db:
            grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE source_id=? LIMIT 1', (entry['id'],)).fetchone()
            target = {'context': {'ownership': 'container', 'permission': {'workspace_id': grant['workspace_id'],
                'resource_key': grant['resource_key'], 'unit_key': grant['unit_key']}}}
            require_resource_permission(db, target)
            article = db.execute('SELECT archive_key FROM resource_versions WHERE digest=?',
                                 ('dde43b2bd240fc6368e3c87fcc288572b611a2e8dea8165a6439898f3053bfda',)).fetchone()[0]
        path = Path(os.environ['DENTRO_SOURCE_ARCHIVE'], article)
        original_bytes = path.read_bytes()
        path.write_bytes(b'changed gazette')
        try:
            with self.repo.connection() as db, self.assertRaises(RouteChanged):
                require_resource_permission(db, target)
        finally:
            path.write_bytes(original_bytes)
        gazette = self.registry.get(original['identity_evidence']['registry_id'])
        gazette['authority_status'] = 'rejected'
        self.registry.revise(gazette, gazette['revision'], 'isolated gazette revocation')
        with self.repo.connection() as db, self.assertRaises(RouteChanged):
            require_resource_permission(db, target)

    def test_late_gazette_rechecks_the_archived_institution_without_refetching(self):
        institution = self.setup_real_sources()
        gazette_source, gazette_entry = self.source, self.entry
        record = self.make_institution_record(institution)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused'), 'inspection_incomplete')
        self.source, self.entry = gazette_source, gazette_entry
        workspace = self.make_gazette()
        from app.ingestion_organizer_gazette_refresh import dispatch_gazette_page_rechecks
        with patch('app.ingestion_inspection.fetch', side_effect=AssertionError('must reuse archived page')):
            jobs = dispatch_gazette_page_rechecks(self.repo, {institution['id']})
        self.assertEqual(len(jobs), 1)
        self.assertEqual(dispatch_gazette_page_rechecks(self.repo, {institution['id']}), [])
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/unused'), 'admitted')
        with self.repo.connection() as db:
            current = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=? AND record_key=?',
                                 (institution['id'], record['record_key'])).fetchone()[0]
        self.assertEqual(current, workspace['id'])

    def test_older_incomplete_page_is_replayed_without_a_network_fetch(self):
        institution = self.setup_real_sources()
        gazette_source, gazette_entry = self.source, self.entry
        record = self.make_institution_record(institution)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused'), 'inspection_incomplete')
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=?',
                             (institution['id'], record['record_key'])).fetchone()
            payload = json.loads(row['payload'])
            payload['links'] = [{key: value for key, value in link.items() if key != 'paragraph_context'} for link in payload['links']]
            db.execute('UPDATE ingestion_inspection_evidence SET payload=? WHERE source_id=? AND record_key=?',
                       (json.dumps(payload), institution['id'], record['record_key']))
        self.source, self.entry = gazette_source, gazette_entry
        workspace = self.make_gazette()
        from app.ingestion_organizer_gazette_refresh import dispatch_gazette_page_rechecks
        with patch('app.ingestion_inspection.fetch', side_effect=AssertionError('must reuse archived page')):
            self.assertEqual(len(dispatch_gazette_page_rechecks(self.repo, {institution['id']})), 1)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/unused'), 'admitted')
        with self.repo.connection() as db:
            row = db.execute('SELECT workspace_id FROM discovery_records WHERE source_id=? AND record_key=?',
                             (institution['id'], record['record_key'])).fetchone()
        self.assertEqual(row['workspace_id'], workspace['id'])

    def test_stale_verified_reference_is_rechecked_and_schedules_readmission(self):
        institution = self.setup_real_sources()
        workspace = self.make_gazette()
        record = self.make_institution_record(institution)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused'), 'inspection_verified')
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=?',
                             (institution['id'], record['record_key'])).fetchone()
            payload = json.loads(row['payload'])
            payload['gazette_reference']['digest'] = '0' * 64
            db.execute('UPDATE ingestion_inspection_evidence SET payload=? WHERE source_id=? AND record_key=?',
                       (json.dumps(payload), institution['id'], record['record_key']))
        from app.ingestion_organizer_gazette_refresh import dispatch_gazette_page_rechecks
        self.assertEqual(len(dispatch_gazette_page_rechecks(self.repo, {institution['id']})), 1)
        self.assertEqual(dispatch_gazette_page_rechecks(self.repo, {institution['id']}), [])
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence WHERE source_id=? AND record_key=?',
                                           (institution['id'], record['record_key'])).fetchone()[0])
        self.assertEqual(payload['gazette_reference']['digest'], 'dde43b2bd240fc6368e3c87fcc288572b611a2e8dea8165a6439898f3053bfda')
        self.assertEqual(payload['gazette_reference']['workspace_id'], workspace['id'])

    def test_wrong_gazette_url_does_not_prove_institution_edition(self):
        institution = self.setup_real_sources()
        self.make_gazette()
        def transform(raw):
            return raw.replace(b'edital-cgu-n-1-de-8-de-outubro-de-2026-737675154',
                               b'edital-other-1-de-8-de-outubro-de-2026-111111111')
        self.make_institution_record(institution, transform)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused'), 'inspection_incomplete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_organizer_links').fetchone()[0], 0)

    def test_an_additional_paragraph_link_prevents_ambiguous_binding(self):
        institution = self.setup_real_sources()
        self.make_gazette()
        def transform(raw):
            target = b'<a class="external-link" href="https://www.cebraspe.org.br/concursos/cgu_26_affc"'
            return raw.replace(target, b'<a href="https://other.example.org/another">Outro concurso</a>' + target)
        self.make_institution_record(institution, transform)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused'), 'inspection_incomplete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_organizer_links').fetchone()[0], 0)


class RealHandoffSqliteTest(RealHandoffAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class RealHandoffPostgresTest(RealHandoffAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
