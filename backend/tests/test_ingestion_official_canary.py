"""Replay archived official bytes; passing these cases does not authorize live cutover."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import base64
import gzip
import hashlib
import json
import os
import re
import unittest
from html.parser import HTMLParser
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from app.ingestion_authority import publisher_scope
from app.ingestion_listing import request_listing
from app.ingestion_registry import validate_reader_result
from app.ingestion_storage import transaction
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
        self.replay_started_at = datetime.now(timezone.utc).isoformat()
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
        request_listing(self.repo, self.source, definition, lane='historical')
        with self.repo.connection() as db:
            self.replay_window = json.loads(db.execute('SELECT payload FROM ingestion_listing_requests WHERE source_id=?', (self.source,)).fetchone()[0])['window']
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
        self.assertEqual(first, 'admitted')
        with patch('app.ingestion_inspection.fetch', return_value=body):
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        with self.repo.connection() as db:
            rows = db.execute('SELECT payload FROM contest_workspaces').fetchall()
        self.assertEqual(len(rows), 1)
        workspace = json.loads(rows[0]['payload'])
        self.assertEqual(workspace['notice_id'], '1/2022')
        self.assertEqual(workspace['identity_state'], 'provisional')
        self.assertIsNone(workspace['institution_id'])
        self.assertIsNone(workspace['original_published_at'])
        turns = 0
        while (job := self.queue.claim(['ingestion_container'])) is not None:
            turns += 1
            self.assertLessEqual(turns, 32)
            self.assertIn(process_job(self.repo, self.queue, job, self.snapshot), {'container_continued', 'container_complete'})
        with self.repo.connection() as db:
            associations = db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0]
            links = [dict(row) for row in db.execute('SELECT url,state,reason FROM ingestion_container_links ORDER BY ordinal')]
            evidence = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
        self.assertIsNone(evidence['reason'])
        self.assertEqual(len(links), 336)
        references = [link for link in links if link['url'] in {
            'https://dspace.almg.gov.br/bitstream/11037/44740/2/CE%20Atualizada%202022-07-30%c2%aaed-Julho%20-%20pdfA.pdf',
            'https://mediaserver.almg.gov.br/acervo/662/213/1662213.pdf'}]
        self.assertEqual(len(references), 2)
        self.assertTrue(all(link['state'] == 'unresolved' and link['reason'] == 'document_section_relationship_unconfirmed' for link in references))
        owned = {link['url'] for link in links if link['state'] == 'owned'}
        self.assertEqual(owned, {'https://mediaserver.almg.gov.br/acervo/728/543/1728543.pdf'})
        daily_editions = [link for link in links if link['reason'] == 'gazette_unit_relationship_unconfirmed']
        self.assertEqual(len(daily_editions), 12)
        self.assertTrue(all(link['state'] == 'unresolved' for link in daily_editions))
        with self.repo.connection() as db:
            resources = [dict(row) for row in db.execute('SELECT resource_key,url FROM linked_resources')]
            grants = db.execute('SELECT COUNT(*) FROM ingestion_resource_grants WHERE active=1').fetchone()[0]
            inventory = db.execute('SELECT COUNT(*) FROM workspace_documents').fetchone()[0]
        self.assertEqual([row['url'] for row in resources], sorted(owned))
        self.assertEqual(grants, 1)
        self.assertEqual(inventory, 1)
        requested = []
        def stop_transport(url, **options):
            self.assertEqual(url, 'https://mediaserver.almg.gov.br/acervo/728/543/1728543.pdf')
            self.assertEqual(options['permission']['exact'], [url])
            requested.append({'url': url, 'permission': options['permission']})
            raise URLError('Intentional canary transport stop; original PDF bytes are not replayed')
        with patch('app.ingestion_downloads.fetch', side_effect=stop_transport):
            fetch = self.queue.claim(['ingestion_fetch'])
            self.assertIsNotNone(fetch)
            self.assertEqual(process_job(self.repo, self.queue, fetch, self.snapshot), 'retry')
        self.assertEqual(len(requested), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 0)
        print('ALMG_EDITION_REPLAY', json.dumps({'source_id': self.source, 'reader_revision': entry['reader']['reader_revision'],
            'started_at_utc': self.replay_started_at, 'finished_at_utc': datetime.now(timezone.utc).isoformat(),
            'requested_scope': {'jurisdiction': 'state', 'state': 'MG', 'branch': 'legislative'},
            'requested_lane': 'historical', 'requested_window': self.replay_window, 'expected': sorted(expected), 'actual_retained_candidates': sorted(actual), 'missing_retained_candidates': [], 'extra': [],
            'actual_admitted_editions': [workspace['notice_id']], 'missing_admitted_editions': [],
            'identity_state': workspace['identity_state'], 'document_associations': associations,
            'container_turns': turns, 'inspected_link_count': len(links), 'active_grants': grants, 'inventory_files': inventory,
            'fetch_permission_probe': {'requested': requested, 'result': 'intentional transport stop; no original PDF bytes replayed',
                'worker_outcome': 'retry'},
            'owned_urls': sorted({link['url'] for link in links if link['state'] == 'owned'}),
            'unresolved_urls': sorted({link['url'] for link in links if link['state'] == 'unresolved'}),
            'reference_link_decisions': references, 'owned_url_basis': 'literal related-link decisions, not verified ownership of every PDF page',
            'cutover_allowed': False, 'unknown': ['employer', 'original_date', 'workplace', 'lifecycle', 'PDF_contents']}))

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
            'started_at_utc': self.replay_started_at, 'finished_at_utc': datetime.now(timezone.utc).isoformat(),
            'requested_lane': 'historical', 'requested_window': self.replay_window, 'expected_candidate_editions': sorted(expected), 'enumerated_publication_cards': len(records),
            'pagination': 'unproven', 'candidate_context': 'not_bound_from_heading', 'cutover_allowed': False}))


class OfficialCanarySqliteTest(OfficialCanaryAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class OfficialCanaryPostgresTest(OfficialCanaryAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
