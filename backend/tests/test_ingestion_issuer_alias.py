import unittest
import tempfile
import os
from pathlib import Path
from unittest.mock import patch

from app.ingestion_html import scoped_html_projection
from app.ingestion_issuer_alias import act_issuer_aliases, same_act_issuer_alias


class IssuerAliasTest(unittest.TestCase):
    def test_original_official_act_contains_both_explicit_names(self):
        body = (Path(__file__).parent / 'fixtures/ifmg-2026-dou-opening.html').read_bytes()
        projection = scoped_html_projection(body, 'https://www.in.gov.br/web/dou/-/edital-n-1.077-de-6-de-outubro-de-2026-737184646',
                                            {'html_class': 'texto-dou'})
        proof = same_act_issuer_alias(projection['text'], 'Instituto Federal de Educação Ciência e Tecnologia de Minas Gerais',
                                     'INSTITUTO FEDERAL DE MINAS GERAIS')
        self.assertEqual(proof['acronym'], 'IFMG')
        self.assertIn('instituto federal de minas gerais - ifmg', proof['alias_passage'])
        self.assertIn('instituto federal de minas gerais',
                      {item['displayed_name'] for item in act_issuer_aliases(projection['text'], proof['legal_name'])})

    def test_short_label_needs_the_same_explicit_acronym(self):
        legal, alias = 'Instituto Federal de Exemplo', 'Instituto do Exemplo'
        for text in ('Instituto Federal de Exemplo (IFE). Instituto do Exemplo - IXY',
                     'Instituto Federal de Exemplo (IFE). Instituto do Exemplo',
                     'Instituto do Exemplo (IFE). Instituto Federal de Outra Cidade (IFE)',
                     'Instituto Federal de Exemplo. Instituto do Exemplo - IFE'):
            with self.subTest(text=text):
                self.assertIsNone(same_act_issuer_alias(text, legal, alias))
        self.assertIsNone(same_act_issuer_alias('Instituto Federal de Exemplo (IFE). IFE', legal, 'IFE'))
        conflicting = ('Instituto Federal de Exemplo (IFE). Instituto do Exemplo - IFE. '
                       'Instituto Federal de Outra Cidade (IFE).')
        self.assertIsNone(same_act_issuer_alias(conflicting, legal, alias))

    def test_legal_name_in_a_late_citation_alone_is_insufficient(self):
        text = ('unrelated text ' * 700) + 'Instituto Federal de Exemplo (IFE). Instituto do Exemplo - IFE'
        self.assertIsNone(same_act_issuer_alias(text, 'Instituto Federal de Exemplo', 'Instituto do Exemplo'))

    def test_real_portal_root_leads_to_its_archived_listing_and_detail(self):
        from app.ingestion_institution_listing import acquire_institution_listing
        fixture = Path(__file__).parent / 'fixtures'
        root = 'https://portal.concursos.ifmg.edu.br/'
        listing = root + 'edital'
        detail = listing + '/ver/168'
        entry = {'id': 'fixture', 'kind': 'institution', 'url': root,
                 'label': 'INSTITUTO FEDERAL DE MINAS GERAIS', 'jurisdiction': 'federal', 'branch': 'executive',
                 'geography': {'jurisdiction': 'federal', 'state': None, 'municipality_id': None}}
        pages = {listing: (fixture / 'ifmg-2026-official-directory.html').read_bytes(),
                 detail: (fixture / 'ifmg-2026-official-contest.html').read_bytes()}
        requests = []
        def fetch(url, **kwargs):
            requests.append(url)
            return pages[url]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder}):
            result = {'pages': [{'url': root}]}
            ready = acquire_institution_listing(entry, (fixture / 'ifmg-2026-portal-root.html').read_bytes(),
                                                {'max_pages': 3, 'request_timeout_seconds': 5}, result, fetch)
        self.assertTrue(ready, result)
        self.assertEqual(requests, [listing, detail])
        self.assertEqual(entry['proposed_definition']['url'], listing)
        self.assertFalse(result['listing_receipt']['complete'])

    def test_real_directory_gazette_and_portal_identify_the_same_edital(self):
        from app.ingestion_institution_listing import acquire_institution_listing
        from app.ingestion_portal_edition import verify_portal_edition
        fixture = Path(__file__).parent / 'fixtures'
        root = 'https://portal.concursos.ifmg.edu.br/'
        listing, detail = root + 'edital', root + 'edital/ver/168'
        bodies = {root: (fixture / 'ifmg-2026-portal-root.html').read_bytes(),
                  listing: (fixture / 'ifmg-2026-official-directory.html').read_bytes(),
                  detail: (fixture / 'ifmg-2026-official-contest.html').read_bytes()}
        article = scoped_html_projection((fixture / 'ifmg-2026-dou-opening.html').read_bytes(),
            'https://www.in.gov.br/web/dou/-/edital-n-1.077-de-6-de-outubro-de-2026-737184646', {'html_class': 'texto-dou'})['text']
        legal = 'Instituto Federal de Educação Ciência e Tecnologia de Minas Gerais'
        entry = {'id': 'fixture', 'kind': 'institution', 'url': root, 'label': 'INSTITUTO FEDERAL DE MINAS GERAIS',
                 'jurisdiction': 'federal', 'branch': 'executive',
                 'geography': {'jurisdiction': 'federal', 'state': None, 'municipality_id': None}}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder}):
            result = {'pages': [{'url': root}]}
            self.assertTrue(acquire_institution_listing(entry, bodies[root], {'max_pages': 3, 'request_timeout_seconds': 5},
                                                        result, lambda url, **kwargs: bodies[url]), result)
        definition = entry['proposed_definition']
        proof = verify_portal_edition(legal, '1077/2026', article, root, bodies[root], definition, bodies[listing], bodies[detail])
        self.assertEqual(proof['detail_url'], detail)
        self.assertEqual(proof['issuer_alias']['acronym'], 'IFMG')
        self.assertIsNone(verify_portal_edition(legal, '1078/2026', article, root, bodies[root], definition, bodies[listing], bodies[detail]))
        self.assertIsNone(verify_portal_edition('Instituto Federal de Outra Cidade', '1077/2026', article, root, bodies[root], definition, bodies[listing], bodies[detail]))
        self.assertIsNone(verify_portal_edition(legal, '1077/2026', article, root, bodies[root], definition, bodies[listing], bodies[detail].replace(b'1077-2026', b'1078-2026')))
