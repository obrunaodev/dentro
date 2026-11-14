"""Original BCB shell cannot prove an empty or complete concurso inventory."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import base64
import gzip
import hashlib
import json
import time
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from app.bootstrap_discovery import initialize_discovery
from app.dispatcher import dispatch_discovery
from app.ingestion_authority import publisher_scope
from collectors.http_cache import _ResponseBody
from test_ingestion_integrated_release import IntegratedReleaseAssertions

ARTIFACT = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-bcb-canary.json'


class ShellInventory(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.modules, self.noscript = [], [], []
        self.in_noscript, self.in_root, self.roots = False, False, 0
        self.root_text = []

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if tag == 'a':
            self.links.append(attributes.get('href'))
        if tag == 'script' and attributes.get('type') == 'module':
            self.modules.append(attributes.get('src'))
        if tag == 'noscript':
            self.in_noscript = True
        if tag == 'app-root':
            self.in_root, self.roots = True, self.roots + 1

    def handle_data(self, text):
        if self.in_noscript:
            self.noscript.append(text)
        if self.in_root:
            self.root_text.append(text)

    def handle_endtag(self, tag):
        if tag == 'noscript':
            self.in_noscript = False
        if tag == 'app-root':
            self.in_root = False


class BcbCanarySqliteTest(unittest.TestCase):
    setUp = IntegratedReleaseAssertions.setUp
    prepare = IntegratedReleaseAssertions.prepare
    record = IntegratedReleaseAssertions.record
    run_job = IntegratedReleaseAssertions.run_job
    repository = staticmethod(lambda path: LocalRepository(str(path)))

    def archive(self):
        artifact = json.loads(ARTIFACT.read_text())
        receipt, = artifact['requests']
        body = gzip.decompress(base64.b64decode(receipt['body']))
        self.assertEqual(len(body), receipt['bytes'])
        self.assertEqual(hashlib.sha256(body).hexdigest(), receipt['sha256'])
        self.assertEqual(receipt['http_evidence']['status'], 200)
        self.assertEqual(receipt['http_evidence']['url'], receipt['requested_url'])
        self.assertEqual(receipt['http_evidence']['final_url'], receipt['requested_url'])
        return artifact, receipt['requested_url'], _ResponseBody(body, receipt['http_evidence'])

    def test_original_html_has_no_finite_edition_inventory_and_is_not_verified_empty(self):
        artifact, _, body = self.archive()
        independent = ShellInventory()
        independent.feed(body.decode('utf-8'))
        self.assertEqual(independent.roots, 1)
        self.assertEqual(''.join(independent.root_text).strip(), '')
        self.assertEqual(independent.links, [])
        self.assertEqual(independent.modules, artifact['independent_raw_inventory']['external_module_scripts'])
        self.assertEqual(''.join(independent.noscript), artifact['independent_raw_inventory']['javascript_required_literal'])
        self.assertIsNone(artifact['scope']['finite_edition_expected_set'])
        self.assertIsNone(artifact['scope']['expected_edition_count'])
        self.assertFalse(artifact['counts_as_covered'])

    def test_raw_shell_validation_without_renderer_does_not_invent_candidates(self):
        _, root, body = self.archive()
        policy = Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json'
        initialize_discovery(self.repo, policy)
        entry = self.registry.get(self.source)
        entry.update(label='Banco Central do Brasil', url=root, kind='institution', jurisdiction='federal',
            branch='executive', geography={'jurisdiction': 'federal', 'state': None, 'municipality_id': None},
            authority_status='approved', definition=None)
        entry.pop('reader_template', None)
        entry['authority_review'] = {'reviewer_id': self.owner, 'evidence_url': root,
            'verified_namespace': root, 'verified_scope': publisher_scope(entry),
            'verified_institution': 'Banco Central do Brasil'}
        self.registry.revise(entry, entry['revision'], 'isolated original HTML authority bootstrap; no reader seed')
        initialize_discovery(self.repo, policy)
        dispatch_discovery(self.repo, self.queue, int(time.time()))
        requested = []
        def fetch(url, **options):
            requested.append(url)
            self.assertEqual(url, root)
            return body
        # Replay the captured raw response; production fetch may render when DENTRO_BROWSER_URL is configured.
        with patch('app.source_validation.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['source_validation']), 'succeeded')
        result = self.registry.get(self.source)
        self.assertEqual(requested, [root])
        self.assertEqual(result['protocol_validation']['status'], 'unsupported')
        self.assertEqual(result['protocol_validation']['reason'], 'no_contest_navigation_or_notice')
        self.assertEqual(result['reader']['state'], 'unsupported')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces WHERE canonical_id IS NULL').fetchone()[0], 0)
        self.assertIsNone(self.queue.claim(['ingestion_listing', 'ingestion_fetch']))
