"""Replay bounded original TCE-MG HTML without claiming active IT contests or complete source coverage."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import base64
import gzip
import hashlib
import json
import re
import time
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urljoin

from app.bootstrap_discovery import initialize_discovery
from app.dispatcher import dispatch_discovery
from app.ingestion_authority import publisher_scope
from collectors.http_cache import _ResponseBody
from test_ingestion_integrated_release import IntegratedReleaseAssertions

ARTIFACT = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-tce-canary.json'


class LiteralAnchors(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base, self.links, self.anchor = base, [], None

    def handle_starttag(self, tag, attributes):
        if tag == 'a':
            self.flush_anchor()
            values = dict(attributes)
            self.anchor = {'url': urljoin(self.base, values.get('href', '')), 'title': values.get('title'), 'text': []}

    def handle_data(self, text):
        if self.anchor is not None:
            self.anchor['text'].append(text)

    def handle_endtag(self, tag):
        if tag == 'a':
            self.flush_anchor()

    def flush_anchor(self):
        if self.anchor is not None:
            self.links.append((self.anchor['url'], self.anchor['title'] or ' '.join(''.join(self.anchor['text']).split())))
            self.anchor = None


class TceCanarySqliteTest(unittest.TestCase):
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
            self.assertEqual(receipt['http_evidence']['sha256'], receipt['sha256'])
            self.assertEqual(receipt['http_evidence']['status'], 200)
            self.assertFalse(receipt['pdf_downloaded'])
            self.assertFalse(receipt['pdf_ownership_verified'])
            pages[receipt['requested_url']] = _ResponseBody(body, receipt['http_evidence'])
        self.assertEqual(len(pages), 3)
        self.assertFalse(artifact['counts_as_covered'])
        self.assertFalse(artifact['scope']['lifecycle_verified'])
        self.assertFalse(artifact['source_cutover_allowed'])
        self.assertEqual(artifact['transport']['credential_environment_keys_present'], [])
        self.assertEqual(artifact['transport']['actual_requests'], len(pages))
        return artifact, pages

    def anchors(self, body, url):
        self.assertEqual(body.http_evidence['content_type'], 'text/html; charset=iso-8859-1')
        # HTTP transport declares Latin-1 while the original HTML meta incorrectly claims UTF-8.
        text = body.decode('iso-8859-1')
        parser = LiteralAnchors(url)
        parser.feed(text)
        parser.flush_anchor()
        return parser.links

    def test_literal_category_editions_form_one_finite_candidate_not_complete_active_catalog(self):
        artifact, pages = self.archives()
        root = artifact['requests'][0]['requested_url']
        expected = {item['url']: item['title'] for item in artifact['expected_candidates']}
        actual = {url: title for url, title in self.anchors(pages[root], root) if re.match(r'Edital\s+\d+/\d{4}', title)}
        self.assertEqual(actual, expected)
        self.assertEqual(artifact['expected_bounded_count'], 1)
        self.assertEqual({item['edition'] for item in artifact['expected_candidates']}, {'1/2025'})
        self.assertIn(b'<div id="paginacao">\r\n</div>', pages[root])
        self.assertIn(b'charset="utf-8"', pages[root])
        self.assertFalse(artifact['pagination']['next_pages_exhausted'])
        previous = artifact['requests'][2]['requested_url']
        labels = [title for _, title in self.anchors(pages[previous], previous)]
        self.assertTrue(any('Edital 01/2018' in title for title in labels))
        self.assertTrue(any('Edital 01/2017' in title for title in labels))
        self.assertTrue(any('01/2014' in title for title in labels))
        self.assertIn(b'EDITAL 002/2006', pages[previous])
        detail = artifact['requests'][1]['requested_url']
        links = self.anchors(pages[detail], detail)
        self.assertTrue(any('cebraspe.org.br/concursos/' in url.lower() for url, _ in links))
        self.assertTrue(any('doc.tce.mg.gov.br/Home/ViewDiario/' in url and 'Homologa' in title for url, title in links))

    def test_current_generic_validation_does_not_fabricate_a_tce_reader(self):
        artifact, pages = self.archives()
        root = artifact['requests'][0]['requested_url']
        policy = Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json'
        initialize_discovery(self.repo, policy)
        entry = self.registry.get(self.source)
        entry.update(label='Tribunal de Contas do Estado de Minas Gerais', url=root, kind='institution',
            jurisdiction='state', branch='independent', geography={'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None},
            authority_status='approved', definition=None)
        entry.pop('reader_template', None)
        entry['authority_review'] = {'reviewer_id': self.owner, 'evidence_url': 'https://www.tce.mg.gov.br/',
            'verified_namespace': 'https://www.tce.mg.gov.br/', 'verified_scope': publisher_scope(entry),
            'verified_institution': entry['label']}
        self.registry.revise(entry, entry['revision'], 'isolated original-byte official TCE canary; no production authority change')
        initialize_discovery(self.repo, policy)
        dispatch_discovery(self.repo, self.queue, int(time.time()))
        requested = []
        def fetch(url, **options):
            requested.append(url)
            self.assertIn(url, pages)
            return pages[url]
        with patch('app.source_validation.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['source_validation']), 'succeeded')
        result = self.registry.get(self.source)
        self.assertEqual(result['reader']['state'], 'navigation_only')
        self.assertEqual(result['protocol_validation']['status'], 'navigation_validated')
        failure = artifact['replay']['listing_acquisition']
        self.assertEqual(result['protocol_validation']['listing_acquisition'], failure)
        self.assertEqual(result['protocol_validation']['menu_acquisition'], artifact['replay']['menu_acquisition'])
        self.assertEqual(requested, [root])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces WHERE canonical_id IS NULL').fetchone()[0], 0)
        self.assertIsNone(self.queue.claim(['ingestion_listing', 'ingestion_fetch']))
