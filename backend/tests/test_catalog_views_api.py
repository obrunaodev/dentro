from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.domain import Opportunity


class CatalogViewsApiTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        with patch.dict(os.environ, {'DENTRO_DATA_DIR': self.folder.name}):
            from app import main
        self.main = main
        self.repo = LocalRepository(str(Path(self.folder.name) / 'api.db'))
        self.owner = self.repo.create_user('owner', 'test')
        self.other = self.repo.create_user('other', 'test')
        self.items = []
        for identity, status, facts in [('active', 'authorized', {}), ('closed', 'closed', {}),
                                         ('final', 'published', {'finalization_confirmed': True})]:
            item = Opportunity(identity, 'Concurso TI', 'Official institution', 'federal', status,
                'unconfirmed' if status == 'authorized' else 'confirmed_it', 'MG', 'statutory', 'concurso',
                'https://official.example.org/' + identity, details={'notice_id': '1/2026'}, lifecycle=facts)
            self.repo.put_reviewed_opportunity(item)
        self.items = self.repo.public_records()
        snapshot = Path(self.folder.name) / 'snapshot.json'
        snapshot.write_text(json.dumps({'items': self.items, 'last_published_at': '2026-11-01T12:00:00Z'}))
        for name, value in [('REPO', self.repo), ('SNAPSHOT_PATH', str(snapshot))]:
            context = patch.object(main, name, value)
            context.start()
            self.addCleanup(context.stop)

    def test_active_catalog_hides_closed_and_final_but_keeps_direct_documents_access(self):
        with patch.object(self.main, 'optional_user', return_value=None):
            result = self.main.catalog()
        self.assertEqual([item['id'] for item in result['items']], ['active'])
        self.assertEqual(self.main.catalog_item('closed')['lifecycle']['stage'], 'registration_closed')
        self.assertEqual(self.main.catalog_item('final')['lifecycle']['stage'], 'finalized')

    def test_retained_views_are_account_owned_and_survive_unconfigured_regions(self):
        self.repo.save(self.owner, 'closed')
        self.repo.save(self.owner, 'final')
        with patch.object(self.main, 'optional_user', return_value={'id': self.owner}):
            self.assertEqual([item['id'] for item in self.main.catalog(view='followed')['items']], ['closed'])
            self.assertEqual([item['id'] for item in self.main.catalog(view='history')['items']], ['final'])
        with patch.object(self.main, 'optional_user', return_value={'id': self.other}):
            self.assertEqual(self.main.catalog(view='history')['items'], [])

    def test_retained_views_require_authentication(self):
        with patch.object(self.main, 'optional_user', return_value=None):
            with self.assertRaises(self.main.HTTPException) as raised:
                self.main.catalog(view='history')
        self.assertEqual(raised.exception.status_code, 401)

    def test_followed_source_urls_are_resolved_from_persisted_origin(self):
        run = self.repo.record_source_run('official-source', {'status': 'partial',
            'checked_at': '2026-11-01T12:00:00Z', 'observations': [
                {'url': 'https://official.example.org/contest', 'title': 'Concurso'}]})
        observation = self.repo.source_observations(run)[0]
        item = Opportunity('bound', 'Analista TI', 'Official institution', 'federal', 'published',
            'confirmed_it', 'MG', 'clt', 'concurso', 'https://official.example.org/opening.pdf', observation['id'])
        self.repo.put_reviewed_opportunity(item)
        self.repo.save(self.owner, 'bound')
        self.assertEqual(self.repo.followed_publication_urls('official-source'), ['https://official.example.org/contest'])
        self.assertEqual(self.repo.followed_publication_urls('another-source'), [])
