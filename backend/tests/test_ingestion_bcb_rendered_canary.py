"""Separate successful BCB rendering from unverified concurso identity and ownership."""
import base64
import gzip
import hashlib
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from collectors.browser_client import render_application_shell
from collectors.namespaces import permission_fingerprint

ARTIFACT = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-bcb-rendered-canary.json'
RAW_ARTIFACT = ARTIFACT.with_name('ingestion-v2-bcb-canary.json')


class ArchiveGroups(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_main = False
        self.heading = None
        self.parts = []
        self.headings = []
        self.year = None
        self.in_label = False
        self.label = []
        self.groups = []

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if tag == 'main':
            self.in_main = True
        if not self.in_main:
            return
        if tag in ('h1', 'h2', 'h4'):
            self.heading, self.parts = tag, []
        if tag == 'span' and 'text' in attributes.get('class', '').split():
            self.in_label, self.label = True, []

    def handle_data(self, text):
        if self.heading is not None:
            self.parts.append(text)
        if self.in_label:
            self.label.append(text)

    def handle_endtag(self, tag):
        if tag == self.heading:
            value = ' '.join(''.join(self.parts).split())
            self.headings.append((tag, value))
            if tag == 'h4':
                self.year = value
            self.heading = None
        if tag == 'span' and self.in_label:
            self.groups.append([self.year, ' '.join(''.join(self.label).split())])
            self.in_label = False
        if tag == 'main':
            self.in_main = False


class BcbRenderedCanaryTest(unittest.TestCase):
    def archive(self):
        receipt = json.loads(ARTIFACT.read_text())
        body = gzip.decompress(base64.b64decode(receipt['body']))
        self.assertEqual(len(body), receipt['bytes'])
        self.assertEqual(hashlib.sha256(body).hexdigest(), receipt['sha256'])
        self.assertEqual(receipt['browser_evidence']['hosts'], ['www.bcb.gov.br'])
        self.assertFalse(receipt['counts_as_covered'])
        return receipt, body

    def test_rendered_groups_are_not_individual_verified_concursos(self):
        receipt, body = self.archive()
        inventory = ArchiveGroups()
        inventory.feed(body.decode('utf-8'))
        expected = receipt['independent_expected']
        self.assertIn(('h1', expected['page_title']), inventory.headings)
        self.assertIn(('h2', expected['authorization_heading']), inventory.headings)
        self.assertEqual(inventory.groups, expected['archive_groups'])
        self.assertEqual(len(inventory.groups), 8)
        self.assertIsNone(expected['finite_concurso_expected_set'])
        self.assertFalse(expected['lifecycle_and_it_eligibility_verified'])

    def test_existing_scoped_browser_fallback_returns_captured_rendered_bytes(self):
        receipt, body = self.archive()
        raw_receipt, = json.loads(RAW_ARTIFACT.read_text())['requests']
        shell = gzip.decompress(base64.b64decode(raw_receipt['body']))
        permission = receipt['capture']['permission']
        result = {'url': receipt['requested_url'], 'html': body.decode('utf-8'),
                  'hosts': receipt['browser_evidence']['hosts'],
                  'permission_fingerprint': permission_fingerprint(permission)}
        with patch.dict('os.environ', {'DENTRO_BROWSER_URL': 'http://browser.fixture'}), \
             patch('collectors.browser_client.urlopen', return_value=io.BytesIO(json.dumps(result).encode())) as request:
            rendered = render_application_shell(receipt['requested_url'], shell, 5 * 1024 * 1024, permission)
        self.assertEqual(bytes(rendered), body)
        request.assert_called_once()
        sent = json.loads(request.call_args.args[0].data)
        self.assertEqual(sent, {'url': receipt['requested_url'], 'permission': permission})
