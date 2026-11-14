"""Replay independently archived CEFET bytes without claiming full source coverage."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import base64
import gzip
import hashlib
import json
import re
import unicodedata
import time
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urljoin

from app.bootstrap_discovery import initialize_discovery
from app.dispatcher import dispatch_discovery
from app.ingestion_authority import publisher_scope
from app.ingestion_listing import request_listing
from app.ingestion_routes import set_route
from app.ingestion_authority import qualified_definition
from collectors.protocols import parse_html
from collectors.http_cache import _ResponseBody
from test_ingestion_integrated_release import IntegratedReleaseAssertions

ARTIFACT = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-cefet-canary.json'


class OfficialLinks(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base, self.links, self.anchor = base, [], None

    def handle_starttag(self, tag, attributes):
        if tag == 'a':
            self.anchor = [dict(attributes).get('href'), []]

    def handle_data(self, text):
        if self.anchor is not None:
            self.anchor[1].append(text)

    def handle_endtag(self, tag):
        if tag == 'a' and self.anchor is not None:
            self.links.append((urljoin(self.base, self.anchor[0] or ''), ' '.join(''.join(self.anchor[1]).split())))
            self.anchor = None


class CefetCanarySqliteTest(unittest.TestCase):
    setUp = IntegratedReleaseAssertions.setUp
    prepare = IntegratedReleaseAssertions.prepare
    record = IntegratedReleaseAssertions.record
    run_job = IntegratedReleaseAssertions.run_job
    repository = staticmethod(lambda path: LocalRepository(str(path)))

    def archives(self):
        artifact = json.loads(ARTIFACT.read_text())
        pages = {}
        for receipt in artifact['requests']:
            body = gzip.decompress(base64.b64decode(receipt['body']))
            self.assertEqual(len(body), receipt['bytes'])
            self.assertEqual(hashlib.sha256(body).hexdigest(), receipt['sha256'])
            self.assertEqual(receipt['http_evidence']['status'], 200)
            pages[receipt['requested_url']] = _ResponseBody(body, receipt['http_evidence'])
        self.assertEqual(len(pages), 3)
        self.assertFalse(artifact['counts_as_covered'])
        return artifact, pages

    def test_archived_root_contains_exact_bounded_technical_edition_navigation(self):
        artifact, pages = self.archives()
        root = artifact['requests'][0]['requested_url']
        links = OfficialLinks(root)
        links.feed(pages[root].decode())
        expected = {item['url']: item['title'] for item in artifact['expected_candidates']}
        actual = {}
        for url, title in links.links:
            normalized = ''.join(char for char in unicodedata.normalize('NFD', title).lower()
                                 if unicodedata.category(char) != 'Mn')
            if re.match(r'concurso publico (?:tecnic|tae)', normalized) and re.search(r'edital.*\d+/\d{4}', normalized):
                actual[url] = title
        self.assertEqual(actual, expected)
        self.assertEqual({item['edition'] for item in artifact['expected_candidates']},
                         {'2/2024', '6/2024', '27/2023', '131/2022', '130/2022', '28/2022', '60/2021'})
        for receipt in artifact['requests'][1:]:
            document_links = OfficialLinks(receipt['requested_url'])
            document_links.feed(pages[receipt['requested_url']].decode())
            self.assertTrue(any('Homologação do Resultado Final' in title and '.pdf' in url for url, title in document_links.links))
            self.assertFalse(receipt['pdf_downloaded'])
            self.assertFalse(receipt['pdf_ownership_verified'])

    def test_actual_validation_worker_acquires_menu_candidates_without_claiming_full_coverage(self):
        artifact, pages = self.archives()
        root = artifact['requests'][0]['requested_url']
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        entry = self.registry.get(self.source)
        entry.update(label='CEFET-MG', url=root, kind='institution', jurisdiction='federal', branch='executive',
            geography={'jurisdiction': 'federal', 'state': None, 'municipality_id': None}, authority_status='approved', definition=None)
        entry.pop('reader_template', None)
        entry['authority_review'] = {'reviewer_id': self.owner, 'evidence_url': root,
            'verified_namespace': root, 'verified_scope': publisher_scope(entry), 'verified_institution': 'CEFET-MG'}
        self.registry.revise(entry, entry['revision'], 'isolated official canary authority bootstrap; not production approval')
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        dispatch_discovery(self.repo, self.queue, int(time.time()))
        requested = []
        def fetch(url, **options):
            requested.append(url)
            self.assertIn(url, pages)
            return pages[url]
        with patch('app.source_validation.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['source_validation']), 'succeeded')
        result = self.registry.get(self.source)
        self.assertEqual(result['reader']['state'], 'enumeration_ready')
        self.assertEqual(result['protocol_validation']['status'], 'sample_validated')
        self.assertEqual(result['protocol_validation']['listing_acquisition']['protocol'], 'institution_menu')
        self.assertFalse(result['protocol_validation']['listing_receipt']['complete'])
        definition = qualified_definition(result)
        rows, metadata = parse_html(pages[root], definition, root)
        candidates = [row for row in rows if row['record_type'] == 'contest_candidate']
        independently_expected = {row['native_id']: {key: row[key] for key in ('native_id', 'title', 'url')}
                                  for row in artifact['independent_menu_expected']['candidate_leaves']}
        actual = {row['record_locator']['native_id']: {'native_id': row['record_locator']['native_id'],
                  'title': row['title'], 'url': row['url']} for row in candidates}
        self.assertEqual(actual, independently_expected)
        self.assertEqual(metadata['raw_rows'], 74)
        self.assertEqual(len(rows), 72)
        self.assertEqual(metadata['unresolved_rows'], 2)
        self.assertEqual({row['native_id'] for row in metadata['menu_receipt']['rows'] if 'reason' in row},
                         {'menu-item-2355', 'menu-item-472'})
        expected_urls = {item['url'] for item in artifact['expected_candidates']}
        self.assertTrue(expected_urls <= {row['url'] for row in candidates})
        self.assertEqual(len(candidates), 51)
        self.assertTrue(all(row['institution'] is None and row['published_at'] is None for row in rows))
        self.assertEqual(metadata['exhaustion'], 'unknown')
        self.assertEqual(requested, [root])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces WHERE canonical_id IS NULL').fetchone()[0], 0)
        # Existing fixture setup explicitly activates this isolated source; no production cohort changes.
        target = {**definition, 'id': self.source, 'registry_id': self.source}
        request_listing(self.repo, self.source, target)
        with patch('collectors.sources.fetch', return_value=pages[root]):
            # Retain candidates, but never claim an unpaginated menu exhausts the source.
            self.assertEqual(self.run_job(['ingestion_listing']), 'blocked')
        with self.repo.connection() as db:
            listing = db.execute("SELECT state,reason FROM ingestion_listing_requests WHERE source_id=? AND lane='current'", (self.source,)).fetchone()
            self.assertEqual((listing['state'], listing['reason']), ('blocked', 'pagination_unproven'))
            observed = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM discovery_records WHERE source_id=?', (self.source,))]
        self.assertEqual({row['record_locator']['native_id'] for row in observed if row['record_type'] == 'contest_candidate'},
                         {row['record_locator']['native_id'] for row in candidates})
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))
