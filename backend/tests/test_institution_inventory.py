import unittest
import tempfile

from app.institution_inventory import directory_entries
from app.source_discovery import _contest_archives


class InstitutionInventoryTest(unittest.TestCase):
    def test_failed_detail_cannot_hide_later_institutions_or_direct_links(self):
        from pathlib import Path
        from unittest.mock import patch
        from app.repository import LocalRepository
        from app.job_queue import JobQueue
        from app.institution_inventory import discover_directory
        from app.source_registry import SourceRegistry
        from platform_fixtures import seed_registry
        definition = {'id': 'directory', 'url': 'https://directory.gov.br', 'entry_tag': 'h3',
            'branch': 'judiciary', 'jurisdiction': 'federal', 'exclude_labels': '^$', 'detail_pages': True}
        listing = b'<h3><a href="/bad">Tribunal A (T1)</a></h3><h3><a href="/good">Tribunal B (T2)</a></h3><h3><a href="https://direct.example.org">Tribunal direto</a></h3>'
        def response(url, **options):
            if url == definition['url']:
                return listing
            if url.endswith('/bad'):
                raise OSError('Publisher unavailable')
            if url.endswith('/good'):
                return b'<a href="https://t2.example.org/">https://t2.example.org/</a>'
            self.fail('An observed external institution site is not a directory detail page')
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}):
            repo = LocalRepository(str(Path(folder) / 'directory.db'))
            seed_registry(repo, folder)
            queue = JobQueue(repo)
            queue.enqueue('official_directory', 'directory', {})
            lease = queue.claim(['official_directory'])
            policy = {'official_directories': [definition], 'request_timeout_seconds': 5, 'max_pages': 1}
            with patch('app.institution_inventory.fetch', side_effect=response):
                first = discover_directory(repo, {'directory_id': 'directory'}, policy, lease)
                second = discover_directory(repo, {'directory_id': 'directory'}, policy, lease, first)
            self.assertEqual(len(first['candidate_ids']), 1)
            self.assertEqual(len(second['candidate_ids']), 2)
            self.assertEqual(second['pending_detail_urls'], ['https://directory.gov.br/bad'])
            self.assertFalse(second['complete_scan'])
            self.assertTrue(all(SourceRegistry(repo).get(key)['authority_status'] == 'pending' for key in second['candidate_ids']))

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

    def test_directory_uses_declared_encoding_for_institution_identity(self):
        definition = {'url': 'https://directory.gov.br', 'entry_tag': 'h3', 'branch': 'executive',
                      'exclude_labels': '^$'}
        body = '<meta charset="windows-1252"><h3><a href="/agency">Instituição Pública</a></h3>'.encode('cp1252')
        self.assertEqual(directory_entries(body, definition)[0]['label'], 'Instituição Pública')

    def test_body_directory_does_not_treat_navigation_or_footer_as_entries(self):
        definition = {'url': 'https://directory.gov.br', 'entry_tag': 'body', 'branch': 'judiciary',
                      'exclude_labels': '^$'}
        body = (b'<body><nav><a href="/unrelated">Other</a></nav>'
                b'<main><a href="/court">Court</a></main>'
                b'<footer><a href="/footer">Footer</a></footer></body>')
        self.assertEqual(directory_entries(body, definition), [
            {'url': 'https://directory.gov.br/court', 'label': 'Court', 'branch': 'judiciary'}])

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

    def test_configured_detail_accepts_explicit_site_with_matching_identity(self):
        from unittest.mock import patch
        from app.institution_inventory import _directory_website
        definition = {'url': 'https://directory.gov.br', 'detail_reader': {
            'scope_tag': 'article', 'scope_class': 'institution', 'identity_tag': 'h1',
            'website_label': 'Site institucional'}}
        for name, host in [('Instituto de Pesquisa Pública', 'https://research.example.org/'),
                           ('Tribunal da Região', 'https://court.example.org/')]:
            item = {'url': 'https://directory.gov.br/detail', 'label': name, 'branch': 'judiciary'}
            body = (f'<article class="institution"><h1>{name}</h1><a href="{host}">Site institucional</a>'
                    '</article><footer><a href="https://unrelated.example.org/">Site institucional</a></footer>').encode()
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder, \
                    patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                    patch('app.institution_inventory.fetch', return_value=body):
                result = _directory_website(item, definition, {'request_timeout_seconds': 5})
                self.assertEqual(result['url'], host)
                self.assertEqual(result['directory_detail']['url'], item['url'])

    def test_configured_detail_rejects_conflict_social_and_ambiguous_links(self):
        from unittest.mock import patch
        from app.institution_inventory import _directory_website
        definition = {'url': 'https://directory.gov.br', 'detail_reader': {
            'scope_tag': 'article', 'scope_class': 'institution', 'identity_tag': 'h1',
            'website_label': 'Site institucional'}}
        item = {'url': 'https://directory.gov.br/detail', 'label': 'Instituto Público', 'branch': 'executive'}
        pages = [
            '<article class="institution"><h1>Outra instituição</h1><a href="https://agency.example.org/">Site institucional</a></article>',
            '<article class="institution"><h1>Instituto Público</h1><a href="https://youtube.com/agency">Site institucional</a></article>',
            '<article class="institution"><h1>Instituto Público</h1><a href="https://agency.example.org/">Site institucional</a><a href="https://other.example.org/">Site institucional</a></article>',
            '<article class="institution"><h1>Instituto Público</h1><a href="https://unrelated.example.org/">Fornecedor</a></article><footer><a href="https://agency.example.org/">Site institucional</a></footer>',
            '<article class="institution"><h1>Instituto Público</h1><footer><a href="https://agency.example.org/">Site institucional</a></footer></article>',
            '<footer><article class="institution"><h1>Instituto Público</h1><a href="https://agency.example.org/">Site institucional</a></article></footer>',
            '<article class="institution"><h1>Instituto Público</h1><a href="https://agency.example.org/">Site institucional</a></article><article class="institution"><h1>Outra</h1></article>',
        ]
        for index, page in enumerate(pages):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as folder, \
                    patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                    patch('app.institution_inventory.fetch', return_value=page.encode()), self.assertRaises(ValueError):
                _directory_website(item, definition, {'request_timeout_seconds': 5})

    def test_configured_directory_is_idempotent_and_bad_detail_does_not_hide_later_entry(self):
        from pathlib import Path
        from unittest.mock import patch
        from app.repository import LocalRepository
        from app.job_queue import JobQueue
        from app.institution_inventory import discover_directory
        from app.source_registry import SourceRegistry
        from platform_fixtures import seed_registry
        definition = {'id': 'fixture', 'url': 'https://directory.gov.br/', 'entry_tag': 'h3',
            'branch': 'judiciary', 'jurisdiction': 'federal', 'exclude_labels': '^$', 'detail_pages': True,
            'detail_reader': {'scope_tag': 'article', 'scope_class': 'institution', 'identity_tag': 'h1',
                              'website_label': 'Site institucional'}}
        pages = {
            definition['url']: b'<h3><a href="/bad">Court A</a></h3><h3><a href="/good">Court B</a></h3>',
            'https://directory.gov.br/bad': b'<article class="institution"><h1>Wrong Court</h1><a href="https://wrong.example.org/">Site institucional</a></article>',
            'https://directory.gov.br/good': b'<article class="institution"><h1>Court B</h1><a href="https://court.example.org/">Site institucional</a></article>',
        }
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}):
            repo = LocalRepository(str(Path(folder) / 'directory.db'))
            seed_registry(repo, folder)
            queue = JobQueue(repo)
            queue.enqueue('official_directory', 'directory', {})
            lease = queue.claim(['official_directory'])
            policy = {'official_directories': [definition], 'request_timeout_seconds': 5, 'max_pages': 3}
            with patch('app.institution_inventory.fetch', side_effect=lambda url, **kwargs: pages[url]):
                first = discover_directory(repo, {'directory_id': 'fixture'}, policy, lease)
                candidate = SourceRegistry(repo).get(first['candidate_ids'][0])
                second = discover_directory(repo, {'directory_id': 'fixture'}, policy, lease, first)
            self.assertEqual(first['candidate_ids'], second['candidate_ids'])
            self.assertEqual(second['pending_detail_urls'], ['https://directory.gov.br/bad'])
            self.assertEqual(candidate['url'], 'https://court.example.org/')
            self.assertEqual(candidate['authority_status'], 'pending')
            self.assertEqual(candidate['revision'], SourceRegistry(repo).get(candidate['id'])['revision'])
            self.assertEqual(candidate['discovery_evidence']['directory_detail']['url'], 'https://directory.gov.br/good')
            self.assertEqual(candidate['discovery_evidence']['directory_detail']['identity'], 'Court B')
            self.assertEqual(candidate['discovery_evidence']['directory_detail']['reader'], definition['detail_reader'])
            self.assertTrue(Path(folder, candidate['discovery_evidence']['directory_detail']['archive_key']).exists())

    def test_directory_detail_reader_configuration_is_validated(self):
        from app.bootstrap_discovery import _validate_directories
        from app.institution_inventory import _directory_website
        from unittest.mock import patch
        definition = {'id': 'fixture', 'url': 'https://directory.gov.br/', 'entry_tag': 'h3',
            'branch': 'judiciary', 'jurisdiction': 'federal', 'exclude_labels': '^$', 'detail_pages': True,
            'host_suffixes': ['.gov.br'], 'detail_reader': {'scope_tag': 'article', 'scope_class': 'institution',
            'identity_tag': 'h1', 'website_label': 'Site institucional'}}
        _validate_directories([definition])
        for change in ({'scope_tag': 'body'}, {'scope_class': 'two classes'}, {'website_label': ''}, {'extra': 'x'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                _validate_directories([{**definition, 'detail_reader': {**definition['detail_reader'], **change}}])
        with self.assertRaises(ValueError):
            _validate_directories([{**definition, 'detail_pages': False}])
        with patch('app.institution_inventory.fetch', side_effect=AssertionError('Unexpected request')):
            with self.assertRaises(ValueError):
                _directory_website({'url': 'https://directory.gov.br/detail'},
                    {**definition, 'detail_reader': {}}, {'request_timeout_seconds': 5})

    def test_accented_institution_vocabulary_matches_official_directory_links(self):
        import json
        from pathlib import Path
        from app.source_discovery import _linked_institutions
        policy = json.loads((Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json').read_text())
        parent = {'id': 'ministry', 'url': 'https://ministry.gov.br/entidades-vinculadas',
                  'jurisdiction': 'federal', 'branch': 'executive',
                  'geography': {'jurisdiction': 'federal', 'state': None, 'municipality_id': None}}
        names = ['Fundação Pública de Pesquisa', 'Agência de Tecnologia', 'Empresa Pública de Transportes']
        body = ''.join(f'<a href="https://institution{n}.gov.br">{name}</a>' for n, name in enumerate(names)).encode()
        self.assertEqual([entry['label'] for entry in _linked_institutions(parent, body, policy)], names)

    def test_pattern_normalization_preserves_uppercase_regex_operators(self):
        from collectors.banks import label_matches
        self.assertTrue(label_matches(r'^AGÊNCIA \S+$', 'Agencia Técnica'))
        self.assertFalse(label_matches(r'^AGÊNCIA \S+$', 'Agencia Técnica Federal'))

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
