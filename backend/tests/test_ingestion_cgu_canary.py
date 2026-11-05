"""Separate an exact observed event API inventory from unproved concurso coverage."""
import base64
import gzip
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import unittest

from collectors.namespaces import permitted_request

ARTIFACT = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-cgu-canary.json'


class DocumentLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        href = attributes.get('href', '')
        if tag == 'a' and '/arquivos/' in href:
            self.links.append(href)


def archived(row):
    body = gzip.decompress(base64.b64decode(row['body']))
    if len(body) != row['bytes'] or hashlib.sha256(body).hexdigest() != row['sha256']:
        raise ValueError('Original CGU capture failed its immutable receipt')
    return body


class CguCanaryTest(unittest.TestCase):
    def setUp(self):
        self.receipt = json.loads(ARTIFACT.read_text())

    def test_one_event_eight_variants_are_independently_matched_in_rendered_dom(self):
        receipt = self.receipt
        for row in receipt['requests']:
            archived(row)
        archived(receipt['observed_application_asset'])
        event = json.loads(archived(receipt['exact_event_api']))
        expected = receipt['independent_expected']
        self.assertEqual(event['idEvento'], expected['event_id'])
        self.assertEqual(event['eventoURL'], expected['event_url_key'])
        self.assertEqual([row['nomeArquivo'] for row in event['arquivosEdital']],
                         [row['file'] for row in expected['attachment_variants']])
        self.assertEqual(len(event['arquivosEdital']), 8)
        self.assertEqual(sum(row['nomeArquivo'].endswith('.pdf') for row in event['arquivosEdital']), 4)
        self.assertEqual([row['area'] for row in event['eventoCargos']], expected['role_labels'])
        parser = DocumentLinks()
        parser.feed(archived(receipt['narrow_api_render']).decode('utf-8'))
        urls = [receipt['observations']['derived_document_prefix'] + row['nomeArquivo']
                for row in event['arquivosEdital']]
        self.assertEqual(parser.links, urls)
        self.assertEqual(len(set(parser.links)), 8)
        self.assertFalse(receipt['counts_as_covered'])
        self.assertFalse(expected['canonical_notice_identity_verified'])
        self.assertFalse(expected['pdf_contents_verified'])

    def test_exact_page_scope_cannot_render_event_api_as_empty_successful_inventory(self):
        receipt = self.receipt
        page = receipt['requests'][1]['requested_url']
        endpoint = receipt['exact_event_api']['requested_url']
        exact = {'roots': [], 'exact': [page]}
        self.assertFalse(permitted_request(endpoint, exact))
        narrow = receipt['narrow_api_render']['permission']
        self.assertTrue(permitted_request(endpoint + '?_=123456', narrow))
        self.assertFalse(permitted_request(endpoint.rsplit('/', 1)[0] + '/unrelated', narrow))
        self.assertFalse(permitted_request('https://www.youtube.com/', narrow))
        for row in receipt['requests'][1:]:
            parser = DocumentLinks()
            parser.feed(archived(row).decode('utf-8'))
            self.assertEqual(parser.links, [])
        event = json.loads(archived(receipt['exact_event_api']))
        self.assertEqual(event['eventoStatus'], 'Abertura')
        self.assertFalse(event['isInscricaoAberta'])
        self.assertIn('04/11/2026', event['periodoInscricao'])
