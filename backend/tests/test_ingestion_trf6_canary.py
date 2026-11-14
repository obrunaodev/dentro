"""Original official TRF6 HTML replay; finite staff cohort, not full source acceptance."""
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

ARTIFACT = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-trf6-canary.json'


class OfficialContent(HTMLParser):
    """Independently retain visible content and publication-row literals from captured pages."""
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta',
            'param', 'source', 'track', 'wbr'}

    def __init__(self, base):
        super().__init__()
        self.base, self.depth, self.scope, self.scopes = base, 0, None, 0
        self.parts, self.links, self.rows, self.lis, self.next = [], [], [], [], []
        self.anchor = None

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if tag not in self.VOID:
            self.depth += 1
        if tag == 'div' and 'ct-inner-content' in attributes.get('class', '').split():
            self.scope, self.scopes = self.depth, self.scopes + 1
        if self.scope is None:
            return
        if tag == 'li':
            self.lis.append({'parts': [], 'links': []})
        if tag == 'a':
            self.anchor = {'url': urljoin(self.base, attributes.get('href', '')), 'parts': []}
            if 'next' in attributes.get('rel', '').split():
                self.next.append(self.anchor['url'])

    def handle_data(self, text):
        if self.scope is None:
            return
        self.parts.append(text)
        for row in self.lis:
            row['parts'].append(text)
        if self.anchor is not None:
            self.anchor['parts'].append(text)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if self.scope is not None:
            if tag == 'a' and self.anchor is not None:
                link = {'url': self.anchor['url'], 'label': ' '.join(''.join(self.anchor['parts']).split())}
                self.links.append(link)
                for row in self.lis:
                    row['links'].append(link)
                self.anchor = None
            if tag == 'li' and self.lis:
                row = self.lis.pop()
                self.rows.append({'text': ' '.join(''.join(row['parts']).split()), 'links': row['links']})
            if self.depth == self.scope:
                self.scope = None
        self.depth -= 1


class IndependentContentScopeTest(unittest.TestCase):
    def test_void_self_closing_tags_do_not_end_scope_or_admit_footer_links(self):
        reader = OfficialContent('https://official.example.org/')
        reader.feed('<div class="ct-inner-content"><br/><a href="opening">Opening</a>'
                    '<br/><a href="result">Result</a></div>'
                    '<footer><a href="unrelated">Outside content</a></footer>')
        self.assertEqual(reader.scopes, 1)
        self.assertEqual(reader.links, [{'url': 'https://official.example.org/opening', 'label': 'Opening'},
                                        {'url': 'https://official.example.org/result', 'label': 'Result'}])
        self.assertNotIn('Outside content', ''.join(reader.parts))
        self.assertEqual(reader.depth, 0)


class Trf6CanarySqliteTest(unittest.TestCase):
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
            self.assertEqual(receipt['http_evidence']['final_url'], receipt['requested_url'])
            pages[receipt['requested_url']] = _ResponseBody(body, receipt['http_evidence'])
        self.assertEqual(len(pages), 3)
        self.assertFalse(artifact['counts_as_covered'])
        return artifact, pages

    def test_independent_staff_edition_and_its_publications_are_not_sixteen_concursos(self):
        artifact, pages = self.archives()
        root, staff, documents = pages
        parsed = []
        for url in pages:
            reader = OfficialContent(url)
            reader.feed(pages[url].decode())
            self.assertEqual(reader.scopes, 1)
            self.assertEqual(reader.next, [])
            parsed.append(reader)
        self.assertEqual({row['label'] for row in parsed[0].links},
                         {'Magistrados', 'Servidores', 'Estagiários', 'ResidênciaJurídica'})
        self.assertIn(staff, {row['url'] for row in parsed[0].links})
        self.assertIn(documents, {row['url'] for row in parsed[1].links})
        expected, = artifact['independent_expected']['candidates']
        self.assertIn(expected['title'], ' '.join(' '.join(parsed[1].parts).split()))
        publications = [row for row in parsed[2].rows if re.match(r'\d{2}/\d{2}/\d{4}:\s*EDITAL Nº\s*\d+\b', row['text'])]
        self.assertEqual(publications, artifact['independent_expected']['numbered_publication_units'])
        self.assertEqual(len(publications), 16)
        self.assertEqual(artifact['independent_expected']['candidate_count'], 1)
        opening, = [row for row in publications if row['text'].startswith('11/10/2024: EDITAL Nº 1 ')]
        homologation, = [row for row in publications if 'HOMOLOGAÇÃO DO CONCURSO PÚBLICO' in row['text']]
        self.assertTrue(any(link['url'].lower().endswith('.pdf') for link in opening['links']))
        self.assertTrue(homologation['text'].startswith('31/07/2025: EDITAL Nº 14 '))
        self.assertFalse(expected['pdf_extraction_verified'])
        self.assertFalse(expected['lifecycle_verified_by_pipeline'])
        self.assertIsNone(artifact['scope']['pagination']['positive_exhaustion_evidence'])

    def test_actual_source_validation_acquires_categories_without_claiming_coverage(self):
        artifact, pages = self.archives()
        root = next(iter(pages))
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        entry = self.registry.get(self.source)
        entry.update(label='TRF6', url=root, kind='institution', jurisdiction='federal', branch='judiciary',
                     geography={'jurisdiction': 'federal', 'state': None, 'municipality_id': None},
                     authority_status='approved', definition=None)
        entry.pop('reader_template', None)
        entry['authority_review'] = {'reviewer_id': self.owner, 'evidence_url': root,
            'verified_namespace': root, 'verified_scope': publisher_scope(entry),
            'verified_institution': 'Tribunal Regional Federal da 6ª Região'}
        self.registry.revise(entry, entry['revision'], 'isolated official HTML authority bootstrap; not production approval')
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
        self.assertEqual(requested, [root])
        self.assertEqual(result['reader']['state'], 'enumeration_ready')
        self.assertEqual(result['protocol_validation']['status'], 'sample_validated')
        self.assertEqual(result['protocol_validation']['listing_acquisition']['protocol'], 'institution_hierarchy')
        self.assertEqual(result['protocol_validation']['menu_acquisition']['reason'], 'institution_menu_root_unconfirmed')
        self.assertEqual(result['protocol_validation']['hierarchy_acquisition']['state'], 'verified')
        self.assertFalse(result['protocol_validation']['listing_receipt']['complete'])
        self.assertEqual(result['definition']['config']['record_reader']['mode'], 'institution_hierarchy')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces WHERE canonical_id IS NULL').fetchone()[0], 0)
        self.assertIsNone(self.queue.claim(['ingestion_listing', 'ingestion_fetch']))
