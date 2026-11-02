import unittest
import tempfile

from app.institution_inventory import directory_entries
from app.source_discovery import _contest_archives


class InstitutionInventoryTest(unittest.TestCase):
    def test_evidenced_official_links_do_not_require_a_government_suffix(self):
        definition = {'url': 'https://directory.gov.br', 'entry_tag': 'h3', 'branch': 'executive',
                      'host_suffixes': ['.gov.br'], 'exclude_labels': '^$'}
        body = b'<h3><a href="https://public-university.example.br">University</a></h3><h3><a href="https://public-company.com.br">Company</a></h3>'
        self.assertEqual(len(directory_entries(body, definition)), 2)

    def test_municipal_directory_requires_an_exact_unambiguous_city_identity(self):
        from app.institution_inventory import _municipal_scope
        definition = {'jurisdiction': 'municipal', 'state': 'AA'}
        cities = {'cidade exemplo': ['1100001'], 'ambigua': ['1100002', '1100003']}
        result = _municipal_scope(cities, {'label': 'Cidade Exemplo'}, definition)
        self.assertEqual(result['municipality_id'], '1100001')
        self.assertIsNone(_municipal_scope(cities, {'label': 'Unknown'}, definition))
        self.assertIsNone(_municipal_scope(cities, {'label': 'Ambigua'}, definition))

    def test_directory_scope_and_funds_are_not_inferred_from_unrelated_links(self):
        definition = {'url': 'https://directory.gov.br', 'entry_tag': 'table',
            'host_suffixes': ['.gov.br', '.jus.br'], 'exclude_labels': r'^fundo\b',
            'branch_markers': {'legislative': 'poder: 1 - legislativo', 'judiciary': 'poder: 2 - judiciario'}}
        body = b'''<a href="https://other.gov.br">Navigation</a><table>
            <tr><td>Poder: 1 - LEGISLATIVO</td></tr>
            <tr><td><a href="https://assembly.gov.br">Assembly</a></td></tr>
            <tr><td><a href="https://fund.gov.br">Fundo especial</a></td></tr>
            <tr><td>Poder: 2 - JUDICIARIO</td></tr>
            <tr><td><a href="https://court.jus.br">Court</a></td></tr>
            <tr><td><a href="https://youtube.com">Channel</a></td></tr></table>'''
        entries = directory_entries(body, definition)
        self.assertEqual([(item['label'], item['branch']) for item in entries],
                         [('Assembly', 'legislative'), ('Court', 'judiciary')])

    def test_federal_headings_are_official_directory_entries(self):
        definition = {'url': 'https://directory.gov.br', 'entry_tag': 'h3', 'branch': 'executive',
                      'host_suffixes': ['.gov.br'], 'exclude_labels': r'^fundo\b'}
        body = b'<nav><a href="/news">News</a></nav><h3><a href="https://agency.gov.br">Agency</a></h3>'
        self.assertEqual(directory_entries(body, definition), [
            {'url': 'https://agency.gov.br', 'label': 'Agency', 'branch': 'executive'}])

    def test_concurso_archives_keep_official_site_boundary(self):
        parent = {'id': 'institution', 'url': 'https://official.gov.br', 'jurisdiction': 'state',
                  'branch': 'legislative', 'geography': {'jurisdiction': 'state', 'state': 'AA', 'municipality_id': None}}
        body = b'<a href="/concursos">Concursos publicos</a><a href="https://youtube.com">Concursos</a>'
        rows = _contest_archives(parent, body)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['kind'], 'institution')
        self.assertEqual(rows[0]['authority_status'], 'pending')

    def test_directory_detail_requires_matching_literal_identity(self):
        from unittest.mock import patch
        from app.institution_inventory import _directory_website
        item = {'url': 'https://directory.jus.br/court', 'label': 'Tribunal Regional Federal (TRF6)', 'branch': 'judiciary'}
        definition = {'url': 'https://directory.jus.br', 'host_suffixes': ['.jus.br']}
        body = b'<a href="https://portal.trf6.jus.br/">https://portal.trf6.jus.br/</a>'
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('app.institution_inventory.fetch', return_value=body):
            result = _directory_website(item, definition, {'request_timeout_seconds': 5})
        self.assertEqual(result['url'], 'https://portal.trf6.jus.br/')
        self.assertEqual(result['directory_detail']['url'], item['url'])

    def test_subordinate_institutions_require_a_directory_page(self):
        from app.source_discovery import _linked_institutions
        parent = {'id': 'ministry', 'url': 'https://ministry.gov.br/entidades-vinculadas',
                  'jurisdiction': 'federal', 'branch': 'executive',
                  'geography': {'jurisdiction': 'federal', 'state': None, 'municipality_id': None}}
        policy = {'institution_directory_terms': ['entidades vinculadas'],
                  'institution_label_pattern': '^universidade', 'institution_host_suffixes': ['.edu.br']}
        body = b'<a href="https://university.edu.br">Universidade Federal</a>'
        self.assertEqual(len(_linked_institutions(parent, body, policy)), 1)
        parent['url'] = 'https://ministry.gov.br/news'
        self.assertEqual(_linked_institutions(parent, body, policy), [])
