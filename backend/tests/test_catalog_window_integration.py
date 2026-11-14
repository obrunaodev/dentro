from postgres_fixtures import PostgreSQLFixture as LocalRepository
from research_fixtures import configured_observation
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from app.domain import Opportunity
from app.snapshot import export_snapshot, read_snapshot


class CatalogWindowIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = LocalRepository(str(Path(self.directory.name) / 'catalog.sqlite'))
        self.path = str(Path(self.directory.name) / 'catalog.json')

    def opening(self, identifier, publication):
        url = f'https://prefeitura.pbh.gov.br/{identifier}'
        day, month, year = publication.split('/')
        return {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                'observations': [configured_observation({'url': url, 'title': f'Concurso {identifier}', 'institution': 'Prefeitura de Belo Horizonte',
                    'published_at': '2026-10-30', 'documents': [{'url': url + '.pdf', 'status': 'extracted',
                        'media_type': 'application/pdf', 'sha256': identifier, 'kind': 'edital', 'pages': [{'page': 1,
                            'text': f'EDITAL {identifier}, DE {day}/{month}/{year}. ABERTURA DO CONCURSO PÚBLICO. '
                                    'Cargo: Analista de Tecnologia da Informação. Regime celetista.'}]}]})]}

    def test_snapshot_excludes_old_opening_even_with_a_recent_diary_publication(self):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 10, 31, 12, tzinfo=tz)
        for identifier, publication in [('01/2021', '30/10/2021'), ('02/2021', '31/10/2021')]:
            self.repo.record_source_run('bh', self.opening(identifier, publication))
        with patch('app.catalog_window.datetime', Clock):
            snapshot = export_snapshot(self.repo, self.path)
        self.assertEqual([item['details']['notice_id'] for item in snapshot['items']], ['02/2021'])
        self.assertEqual(snapshot['catalog_window'], {'years': 5, 'from_date': '2021-10-31', 'as_of': '2026-10-31'})
        self.assertEqual(len(self.repo.catalog()), 2)
        self.assertEqual(len(self.repo.source_observations()), 2)

    def test_published_snapshot_ages_out_without_deleting_the_approved_record(self):
        class OpeningDay(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 10, 31, 12, tzinfo=tz)
        class NextDay(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 11, 1, 12, tzinfo=tz)
        self.repo.record_source_run('bh', self.opening('01/2021', '31/10/2021'))
        with patch('app.catalog_window.datetime', OpeningDay):
            first = export_snapshot(self.repo, self.path)
        self.assertEqual(len(first['items']), 1)
        with patch('app.catalog_window.datetime', NextDay):
            second = export_snapshot(self.repo, self.path)
        self.assertEqual(second['items'], [])
        self.assertEqual(len(self.repo.catalog()), 1)
        self.assertEqual(read_snapshot(self.path), second)

    def test_unknown_age_is_not_published_and_following_does_not_expand_the_public_window(self):
        user = self.repo.create_user('subscriber', 'test')
        unknown = Opportunity('unknown', 'Concurso', 'Órgão', 'state', 'published', 'confirmed_it',
                              'MG', 'clt', 'concurso', 'https://example.org/unknown.pdf')
        self.repo.put_reviewed_opportunity(unknown)
        self.repo.record_source_run('bh', self.opening('01/2019', '01/01/2019'))
        old = next(item for item in self.repo.catalog() if item['id'] != 'unknown')
        self.repo.save(user, old['id'])
        snapshot = export_snapshot(self.repo, self.path)
        self.assertEqual(snapshot['items'], [])
        self.assertEqual(self.repo.saved(user), [old['id']])
        self.assertNotIn('subscriber', json.dumps(snapshot))


if __name__ == '__main__':
    unittest.main()
