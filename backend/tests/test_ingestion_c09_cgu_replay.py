"""Check the actual CGU evidence and keep unresolved edition ownership explicit."""
import base64
import gzip
import hashlib
import json
from pathlib import Path
import unittest

from app.ingestion_container import edition_relationship
from app.ingestion_inspection_cpu import inspect_page
from app.ingestion_organizer_acquisition import _reader
from collectors.auxiliary_event_records import captured_event_record
from collectors.browser_client import RenderedBody
from collectors.http_cache import _ResponseBody
from test_ingestion_auxiliary_api import recipe
from test_ingestion_auxiliary_records import original_capture

ROOT = Path(__file__).resolve().parents[2] / 'docs/verification'


class CguRealReplayTest(unittest.TestCase):
    def test_institution_page_does_not_by_itself_prove_edital_number(self):
        receipt = json.loads((ROOT / 'ingestion-v2-cgu-canary.json').read_text())['requests'][0]
        raw = gzip.decompress(base64.b64decode(receipt['body']))
        self.assertEqual(hashlib.sha256(raw).hexdigest(), receipt['sha256'])
        inspected = inspect_page(_ResponseBody(raw, receipt['http_evidence']), receipt['requested_url'], {'html_tag': 'main'})
        links = [link for link in inspected['links'] if link['url'] == receipt_url()]
        self.assertEqual(len(links), 1)
        self.assertEqual(edition_relationship(links[0], '1/2026'), ('unresolved', 'edition_relationship_unconfirmed'))

    def test_exact_live_event_capture_matches_ten_publications_but_not_legal_identity(self):
        args = recent_capture()
        dom = args[3]
        record, _ = captured_event_record(*args)
        self.assertEqual(len(record['observed_links']), 10)
        self.assertIsNone(record['contest_metadata']['notice_id'])
        self.assertIsNone(record['institution'])
        previous, _ = original_capture()
        old, _ = captured_event_record(*previous)
        self.assertEqual(record['record_key'], old['record_key'])
        self.assertNotEqual(record['record_locator']['semantic_digest'], old['record_locator']['semantic_digest'])
        definition, reason = _reader({}, {'notice_id': '1/2026'}, dom)
        self.assertIsNone(definition)
        self.assertEqual(reason, 'exact_concurso_page_structure_or_identity_unconfirmed')


def recent_capture():
    descriptor, page, script, _, _ = recipe()
    capture = json.loads((ROOT / 'ingestion-v2-c09-cgu-capture.json').read_text())
    raw = gzip.decompress(base64.b64decode(capture['dom']['body']))
    if hashlib.sha256(raw).hexdigest() != capture['dom']['sha256']:
        raise ValueError('Captured DOM bytes do not match the receipt')
    report = capture['capture']
    dom = RenderedBody(raw, {'url': descriptor['canonical_page_url'], 'representation': 'rendered_utf8',
        'sha256': capture['dom']['sha256'], 'capture': report})
    archives = {'dom': 'auxiliary/' + capture['dom']['sha256'], 'api': 'auxiliary/' + report['event']['sha256'],
                'shell': 'auxiliary/' + hashlib.sha256(page).hexdigest(),
                'script': 'auxiliary/' + hashlib.sha256(script).hexdigest()}
    return [descriptor, page, script, dom, report, capture['request']['permission'], capture['request']['capture'], archives]


def receipt_url():
    return 'https://www.cebraspe.org.br/concursos/cgu_26_affc'


class CguWorkerAssertions:
    from test_ingestion_auxiliary_worker import AuxiliaryWorkerAssertions as base
    setUp = base.setUp
    prepare = base.prepare
    record = base.record
    candidate = base.candidate
    run_inspection_fetch = base.run_inspection_fetch
    inspected = base.inspected
    scan = base.scan
    retain = base.retain
    job = base.job
    institution_link = base.institution_link
    acquire = base.acquire
    fetch = base.fetch
    run_worker = base.run_worker

    def test_real_capture_reaches_verified_parent_edition_with_synthetic_institution_edge(self):
        import copy
        from app.ingestion_authority import _authority_fingerprint
        from app.ingestion_listing import request_listing
        from app.ingestion_routes import set_route
        from app.source_registry import SourceRegistry

        self.institution_link(target=receipt_url())
        entry, outcome, _ = self.acquire()
        self.assertEqual(outcome, 'organizer_reader_ready')
        args = recent_capture()
        descriptor = args[0]
        proof = entry['authority_evidence']
        descriptor['parent'] = {'registry_id': entry['id'], 'authority_fingerprint': _authority_fingerprint(entry),
            'organizer_link_id': proof['organizer_link_id'], 'organizer_link_fingerprint': proof['organizer_link_fingerprint']}
        self.args = args
        template = copy.deepcopy(entry['definition'])
        template['config'] = {'record_reader': {'mode': 'auxiliary_event', 'descriptor': descriptor,
            'capture': args[6], 'shell_policy': 'current_exact_script'}}
        entry['reader_template'] = entry['definition'] = template
        registry = SourceRegistry(self.repo)
        registry.revise(entry, entry['revision'], 'test-only explicit exact event recipe')
        self.source = entry['id']
        with self.repo.connection() as db:
            for name in ('discovery_policy.json', 'coverage_policy.json'):
                payload = (Path(__file__).resolve().parents[1] / 'reference_data' / name).read_text()
                db.execute('INSERT INTO reference_datasets VALUES (?,?,?) ON CONFLICT DO NOTHING', (name, payload, 'isolated fixture'))
        self.queue.enqueue('source_validation', 'c09-validation', {'source_id': self.source})
        self.assertEqual(self.run_worker('source_validation'), 'succeeded')
        self.entry = registry.get(self.source)
        set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'isolated test cohort'})
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.source})
        self.assertEqual(self.run_worker('ingestion_listing'), 'blocked')
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            rows = db.execute('SELECT workspace_id,payload FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchall()
            self.assertEqual(len(rows), 5)
            self.assertEqual({row['workspace_id'] for row in rows}, {self.parent_workspace['id']})
            self.assertTrue(all(json.loads(row['payload'])['url'].endswith('.pdf') for row in rows))


import test_ingestion_contracts as contracts
import os


class CguWorkerSqliteTest(CguWorkerAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class CguWorkerPostgresTest(CguWorkerAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
