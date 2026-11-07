import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.ingestion_directory_evidence import verify_directory_issuer
from app.ingestion_directory_lookup import collect_directory_issuer
from app.ingestion_directory_jobs import directory_result_state


class DirectoryEvidenceTest(unittest.TestCase):
    def test_a_match_does_not_override_an_incomplete_region(self):
        self.assertEqual(directory_result_state([{'state': 'matched'}, {'state': 'incomplete'}]), 'incomplete')
        self.assertEqual(directory_result_state([{'state': 'matched'}, {'state': 'matched'}]), 'ambiguous')
    def setUp(self):
        self.folder = Path(__file__).parent / 'fixtures'
        self.root = (self.folder / 'conarq-2026-root.json').read_bytes()
        self.pages = [(self.folder / f'conarq-2026-state-page-{number}.json').read_bytes() for number in (1, 2, 3)]
        self.detail = (self.folder / 'conarq-2026-ifmg-detail.json').read_bytes()
        self.hierarchy = 'Ministério da Educação/Instituto Federal de Educação, Ciência e Tecnologia de Minas Gerais'

    def verify(self, root=None, pages=None, detail=None, state='Minas Gerais', hierarchy=None):
        return verify_directory_issuer(self.root if root is None else root, self.pages if pages is None else pages,
            self.detail if detail is None else detail, state, self.hierarchy if hierarchy is None else hierarchy)

    def test_real_directory_and_three_pages_prove_the_actual_issuer(self):
        proof = self.verify()
        self.assertIsNotNone(proof)
        self.assertEqual(proof['directory_items'], 72)
        self.assertEqual(proof['parent'], 'Ministério da Educação')
        self.assertEqual(proof['website_literal'], 'http://www.ifmg.edu.br/portal')
        self.assertTrue(proof['detail_url'].endswith('/instituto-federal-de-educacao-ciencia-e-tecnologia-de-minas-gerais'))

    def test_incomplete_duplicate_or_out_of_order_pages_cannot_prove_identity(self):
        for pages in (self.pages[:2], [self.pages[0], self.pages[2], self.pages[1]],
                      [self.pages[0], self.pages[0], self.pages[2]]):
            with self.subTest(count=len(pages)):
                self.assertIsNone(self.verify(pages=pages))

    def test_wrong_state_parent_or_identity_is_unresolved(self):
        self.assertIsNone(self.verify(state='Outra Região'))
        self.assertIsNone(self.verify(hierarchy='Ministério da Saúde/Instituto Federal de Educação, Ciência e Tecnologia de Minas Gerais'))
        self.assertIsNone(self.verify(hierarchy='Ministério da Educação/Instituto Federal de Outro Estado'))
        document = json.loads(self.detail)
        document['title'] = 'Outra instituição'
        self.assertIsNone(self.verify(detail=json.dumps(document).encode()))

    def test_configured_lookup_uses_only_observed_directory_links(self):
        web = 'https://www.gov.br/conarq/pt-br/servicos-1/consulta-as-entidades-custodiadoras-de-acervos-arquivisticos-cadastradas'
        api = 'https://www.gov.br/conarq/++api++/pt-br/servicos-1/consulta-as-entidades-custodiadoras-de-acervos-arquivisticos-cadastradas'
        region = '/entidades-custodiadoras-no-estado-de-minas-gerais'
        detail = region + '/instituto-federal-de-educacao-ciencia-e-tecnologia-de-minas-gerais'
        pages = {api + '?b_size=100': self.root, api + region + '?b_start=0&b_size=100':
                 (self.folder / 'conarq-2026-state-all.json').read_bytes(), api + detail: self.detail}
        seen = []
        def fetch(url, **kwargs):
            self.assertEqual(kwargs['permission'], {'roots': [api], 'exact': []})
            seen.append(url)
            return pages[url]
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory}):
            result = collect_directory_issuer({'api_root': api, 'web_root': web}, 'Minas Gerais', self.hierarchy, fetch)
        self.assertEqual(result['state'], 'matched')
        self.assertEqual(result['proof']['directory_items'], 72)
        self.assertEqual(seen, [api + '?b_size=100', api + region + '?b_start=0&b_size=100', api + detail])

    def test_unrelated_directory_response_never_causes_an_external_request(self):
        root = json.loads(self.root)
        target = next(row for row in root['items'] if row['title'].endswith('Minas Gerais'))
        target['@id'] = 'https://other.example.org/directory'
        with self.assertRaisesRegex(ValueError, 'namespace'):
            collect_directory_issuer({'api_root': 'https://www.gov.br/conarq/++api++/directory',
                'web_root': 'https://www.gov.br/conarq/directory'}, 'Minas Gerais', self.hierarchy,
                lambda *args, **kwargs: json.dumps(root).encode())
