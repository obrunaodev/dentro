from postgres_fixtures import PostgreSQLFixture as LocalRepository
import tempfile
import unittest
from pathlib import Path

from app.publication_sources import discover_publication_institutions
from app.source_registry import SourceRegistry
from platform_fixtures import seed_registry


class PublicationSourceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = LocalRepository(str(Path(directory.name) / 'sources.sqlite'))
        entry = seed_registry(self.repo, directory.name)
        self.act = {'url': 'https://publisher.example.org/act', 'act_isolated': True,
                    'pages': [{'page': 1, 'text': 'Concurso público para Contador. Vagas: 2.'}]}
        self.authority = {'url': 'https://ipqaa.org.br/concursos', 'role': 'institution',
                          'discovered_from': self.act['url'], 'evidence': 'Site oficial do Instituto de Pesquisa'}
        self.observation = {'url': self.act['url'], 'institution': 'Instituto de Pesquisa (IPQ-AA)',
                            'source_definition': entry['definition'], 'documents': [self.act],
                            'source_authorities': [self.authority]}

    def test_official_institution_discovery_precedes_it_filtering_and_is_idempotent(self):
        for _ in range(2):
            discover_publication_institutions(self.repo, {'observations': [self.observation]})
        candidates = SourceRegistry(self.repo).pending()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['url'], self.authority['url'])
        self.assertIsNone(candidates[0]['definition'])
        self.assertEqual(candidates[0]['provenance_url'], self.act['url'])

    def test_mixed_editions_and_unrelated_links_do_not_create_publishers(self):
        for changes in ({'role': 'organizer'}, {'discovered_from': 'https://unrelated.org.br/'},
                        {'url': 'https://youtube.com/example'}):
            with self.subTest(changes=changes):
                self.observation['source_authorities'] = [{**self.authority, **changes}]
                discover_publication_institutions(self.repo, {'observations': [self.observation]})
        self.observation['source_authorities'] = [self.authority]
        self.act['act_isolated'] = False
        discover_publication_institutions(self.repo, {'observations': [self.observation]})
        self.assertEqual(SourceRegistry(self.repo).pending(), [])
