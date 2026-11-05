"""Replay archived official bytes; passing these cases does not authorize live cutover."""
import base64
import gzip
import hashlib
import json
import os
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from app.ingestion_authority import publisher_scope
from app.ingestion_listing import request_listing
from app.ingestion_registry import validate_reader_result
from app.ingestion_storage import transaction
from app.repository import LocalRepository
from app.worker import process_job
from test_ingestion_integrated_release import IntegratedReleaseAssertions
import test_ingestion_contracts as contracts

ARTIFACT = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-official-canary-preparation.json'


class EditionLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.editions = set()

    def handle_starttag(self, tag, attributes):
        target = dict(attributes).get('href', '')
        match = re.fullmatch(r'/transparencia/concursos-publicos/editais/edital-1-(\d{4})/', target)
        if tag == 'a' and match:
            self.editions.add('1/' + match.group(1))


class OfficialCanaryAssertions:
    setUp = IntegratedReleaseAssertions.setUp
    prepare = IntegratedReleaseAssertions.prepare
    record = IntegratedReleaseAssertions.record
    run_job = IntegratedReleaseAssertions.run_job

    def archived(self):
        artifact = json.loads(ARTIFACT.read_text())
        archive = artifact['embedded_archives']['almg_listing']
        body = gzip.decompress(base64.b64decode(archive['body']))
        self.assertEqual(hashlib.sha256(body).hexdigest(), archive['sha256'])
        self.assertEqual(len(body), archive['bytes'])
        links = EditionLinks()
        links.feed(body.decode())
        self.assertEqual(links.editions, {'1/2022', '1/2013', '1/2007'})
        expected = {item['edition'] for item in artifact['almg']['edition_navigation']
            if item['window_decision'].startswith('within_window')}
        self.assertEqual(expected, {'1/2022'})
        return artifact, body, expected

    def reader(self, config):
        artifact, body, expected = self.archived()
        entry = self.registry.get(self.source)
        entry.update(label='Assembleia Legislativa de Minas Gerais', url=artifact['almg']['requested_url'],
            jurisdiction='state', branch='legislative', kind='institution', authority_status='approved',
            geography={'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None})
        entry['provenance_url'] = 'https://www.almg.gov.br/transparencia/concursos-publicos/'
        entry['authority_review'] = {'reviewer_id': self.owner, 'evidence_url': entry['provenance_url'],
            'verified_namespace': entry['url'],
            'verified_scope': publisher_scope(entry), 'verified_institution': entry['label']}
        entry['definition'] = {'url': artifact['almg']['observed_url'], 'label': entry['label'], 'adapter': 'html', 'role': 'institution',
            'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'geography': entry['geography'],
            'allowed_hosts': ['www.almg.gov.br'], 'path_prefix': '/transparencia/concursos-publicos/', 'config': config}
        self.registry.revise(entry, entry['revision'], 'isolated replay of independently archived official HTML')
        entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, entry, {'status': 'sample_validated', 'enumeration_verified': True})
        definition = {**entry['definition'], 'registry_id': self.source}
        request_listing(self.repo, self.source, definition)
        with patch('collectors.sources.fetch', return_value=body):
            outcome = self.run_job(['ingestion_listing'])
        return entry, body, expected, outcome

    def test_official_edition_heading_is_one_candidate_without_invented_employer_or_dates(self):
        entry, body, expected, outcome = self.reader({'listing_tag': 'div', 'listing_class': 'mt-5',
            'document': {'html_tag': 'main'}, 'record_reader': {'self_link': True,
                'record': {'tag': 'div', 'class': 'col-12'}, 'kind': 'contest_candidate',
                'fields': {'title': {'tag': 'div', 'class': 'text-dark'}}}})
        self.assertEqual(outcome, 'idle')
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
        record = json.loads(row['payload'])
        actual = {match.group(1) for match in re.finditer(r'Edital (\d+/\d{4})', record['title'])}
        self.assertEqual(actual, expected)
        self.assertIsNone(record['institution'])
        self.assertIsNone(record['published_at'])
        self.assertIsNone(record['original_published_at'])
        admission = self.queue.claim(['ingestion_admission'])
        self.assertIsNotNone(admission)
        first = process_job(self.repo, self.queue, admission, self.snapshot)
        self.assertEqual(first, 'waiting_inspection')
        with patch('app.ingestion_inspection.fetch', return_value=body):
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        with self.repo.connection() as db:
            workspaces = db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0]
            associations = db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0]
            evidence = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
        self.assertEqual(workspaces, 0)
        self.assertEqual(associations, 0)
        self.assertTrue(evidence['reason'])
        print('ALMG_EDITION_REPLAY', json.dumps({'source_id': self.source, 'reader_revision': entry['reader']['reader_revision'],
            'expected': sorted(expected), 'actual_retained_candidates': sorted(actual), 'missing_retained_candidates': [], 'extra': [],
            'actual_admitted_editions': [], 'missing_admitted_editions': sorted(expected),
            'inspection_reason': evidence['reason'], 'document_associations': associations,
            'cutover_allowed': False, 'unknown': ['employer', 'original_date', 'workplace', 'lifecycle', 'document_ownership']}))

    def test_official_publication_cards_remain_partial_without_edition_context_or_pagination_proof(self):
        entry, body, expected, outcome = self.reader({'listing_tag': 'main', 'record_reader': {
            'record': {'tag': 'article'}, 'link': {'tag': 'a', 'class': 'link-gray-700'}, 'kind': 'publication',
            'fields': {'title': {'tag': 'h2'}, 'published_at': {'tag': 'small'}}}})
        self.assertEqual(outcome, 'ready')
        with self.repo.connection() as db:
            rows = db.execute('SELECT payload FROM discovery_records WHERE source_id=?', (self.source,)).fetchall()
            request = db.execute('SELECT state,reason FROM ingestion_listing_requests WHERE source_id=?', (self.source,)).fetchone()
        self.assertEqual(len(rows), 5)
        records = [json.loads(row['payload']) for row in rows]
        self.assertTrue(all(record['institution'] is None for record in records))
        self.assertTrue(all(record['record_type'] == 'publication' for record in records))
        self.assertTrue(all(record['url'].startswith('https://mediaserver.almg.gov.br/acervo/') for record in records))
        self.assertEqual(request['state'], 'ready')
        self.assertTrue(request['reason'])
        with self.repo.connection() as db:
            coverage = db.execute("SELECT state FROM ingestion_coverage WHERE stage='listing_enumeration'").fetchone()
        self.assertEqual(coverage['state'], 'blocked')
        print('ALMG_PUBLICATION_REPLAY', json.dumps({'source_id': self.source, 'reader_revision': entry['reader']['reader_revision'],
            'expected_candidate_editions': sorted(expected), 'enumerated_publication_cards': len(records),
            'pagination': 'unproven', 'candidate_context': 'not_bound_from_heading', 'cutover_allowed': False}))


class OfficialCanarySqliteTest(OfficialCanaryAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class OfficialCanaryPostgresTest(OfficialCanaryAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
