from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from app.domain import Opportunity
from app.scheduler import run_once
from app.collection import configured_targets
from app.snapshot import export_snapshot, read_snapshot


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.repo = LocalRepository(str(root / 'db.sqlite'))
        from platform_fixtures import seed_registry
        seed_registry(self.repo, root)
        self.snapshot = str(root / 'public' / 'catalog.json')
        user = self.repo.create_user('admin', '123456', 'admin')
        self.repo.set_region_preferences(user, {'scopes': ['federal'], 'states': [
            {'code': 'DF', 'name': 'Distrito Federal', 'cities': []}],
            'branches': ['judiciary'], 'search_terms': ['concurso público'], 'role_terms': ['Analista de TI']})
        self.repo.set_collection_sources(user, [{'label': 'Publicação escolhida', 'url': 'https://publisher.example.org/',
            'adapter': 'html', 'jurisdiction': 'federal', 'branch': 'judiciary', 'role': 'gazette',
            'geography': {'jurisdiction': 'federal', 'state': None, 'municipality_id': None}, 'config': {}}])
        self.repo.set_profile(user, 'segredo do perfil')
        self.repo.add_document(user, 'private', 'documento privado', '/private/file.pdf')
        self.result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-01-02T12:00:00Z',
                       'observations': [{'title': 'Edital', 'url': 'https://example.org/edital',
                                         'published_at': '2026-01-01', 'sheet': 'Autorizações',
                                         'row': '12', 'workbook_url': 'https://example.org/source.xlsx'}]}

    def test_public_snapshot_excludes_private_data_and_is_idempotent(self):
        run_id = self.repo.record_source_run('dou', self.result)
        obs = self.repo.source_observations(run_id)[0]
        item = Opportunity('1', 'Analista', 'Órgão', 'federal', 'published', 'confirmed_it',
                           'MG', 'statutory', 'concurso', obs['url'], obs['id'],
                           details={'notice_id': '1/2026'})
        self.assertTrue(self.repo.put_reviewed_opportunity(item))
        first = export_snapshot(self.repo, self.snapshot)
        original_bytes = Path(self.snapshot).read_bytes()
        self.assertEqual(first['items'][0]['source_checked_at'], '2026-01-02T12:00:00Z')
        self.assertEqual(first['items'][0]['source_published_at'], '2026-01-01')
        self.assertEqual(first['items'][0]['source_location'], {'sheet': 'Autorizações', 'row': '12',
                                                                 'workbook_url': 'https://example.org/source.xlsx'})
        self.assertNotIn('segredo', original_bytes.decode())
        self.assertNotIn('documento privado', original_bytes.decode())
        self.assertNotIn('observation_id', original_bytes.decode())
        self.assertEqual(export_snapshot(self.repo, self.snapshot), first)
        self.assertEqual(Path(self.snapshot).read_bytes(), original_bytes)
        self.assertTrue(self.repo.put_reviewed_opportunity(replace(item, title='Analista de TI'), expected_revision=first['items'][0]['revision']))
        updated = export_snapshot(self.repo, self.snapshot)['items'][0]
        self.assertEqual(updated['title'], 'Analista de TI')
        self.assertEqual([version['title'] for version in updated['history']], ['Analista', 'Analista de TI'])
        self.assertEqual(updated['history'][0]['source_url'], obs['url'])
        self.assertNotIn('observation_id', json.dumps(updated['history']))

    def test_deadline_provenance_tracks_changes_not_latest_document(self):
        item = Opportunity('1', 'Analista', 'Órgão', 'mg', 'published', 'confirmed_it',
                           'MG', 'clt', 'concurso', 'https://example.org/original',
                           registration_deadline='2026-11-10', details={'notice_id': '1/2026'})
        self.repo.put_reviewed_opportunity(item)
        revision = self.repo.public_records()[0]['revision']
        self.repo.put_reviewed_opportunity(replace(item, title='Analista de TI', source_url='https://example.org/other'), revision)
        snapshot = export_snapshot(self.repo, self.snapshot)['items'][0]
        self.assertEqual(snapshot['field_sources']['registration_deadline']['source_url'],
                         'https://example.org/original')
        self.repo.put_reviewed_opportunity(replace(item, registration_deadline='2026-11-17',
                                                    source_url='https://example.org/amendment'), snapshot['revision'])
        snapshot = export_snapshot(self.repo, self.snapshot)['items'][0]
        self.assertEqual(snapshot['registration_deadline'], '2026-11-17')
        self.assertEqual(snapshot['field_sources']['registration_deadline']['source_url'],
                         'https://example.org/amendment')
        self.assertEqual([version['registration_deadline'] for version in snapshot['history']],
                         ['2026-11-10', '2026-11-10', '2026-11-17'])

    def test_run_once_records_each_source_without_publishing_observations(self):
        def collector(source, **arguments):
            return {'source': source, 'status': 'failed', 'checked_at': '2026-01-01T00:00:00Z',
                    'observations': []}
        self.assertEqual(len(run_once(self.repo, self.snapshot, collector)), len(configured_targets(self.repo)))
        self.assertEqual(len(self.repo.source_runs()), len(configured_targets(self.repo)))
        self.assertEqual(json.loads(Path(self.snapshot).read_text())['items'], [])

    def test_failed_replacement_preserves_previous_snapshot(self):
        original = export_snapshot(self.repo, self.snapshot)
        item = Opportunity('1', 'Analista', 'Órgão', 'mg', 'published', 'confirmed_it',
                           'MG', 'clt', 'concurso', 'https://example.org/edital', details={'notice_id': '1/2026'})
        self.repo.put_reviewed_opportunity(item)
        with patch('app.snapshot.os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                export_snapshot(self.repo, self.snapshot)
        self.assertEqual(read_snapshot(self.snapshot), original)
        self.assertEqual(len(list(Path(self.snapshot).parent.glob('.catalog.json.*'))), 0)

    def test_catalog_generations_are_immutable_and_link_to_previous_publication(self):
        original = export_snapshot(self.repo, self.snapshot)
        original_file = Path(self.snapshot).parent / original['snapshot_file']
        original_bytes = original_file.read_bytes()
        item = Opportunity('1', 'Analista', 'Órgão', 'federal', 'published', 'confirmed_it',
                           'MG', 'clt', 'concurso', 'https://example.org/edital', details={'notice_id': '1/2026'})
        self.repo.put_reviewed_opportunity(item)
        updated = export_snapshot(self.repo, self.snapshot)
        self.assertEqual(updated['previous_snapshot_id'], original['snapshot_id'])
        self.assertEqual(updated['item_count'], 1)
        self.assertEqual(original_file.read_bytes(), original_bytes)
        self.assertEqual(read_snapshot(str(Path(self.snapshot).parent / updated['snapshot_file'])), updated)
        updated['items'][0]['title'] = 'Corrupted title'
        Path(self.snapshot).write_text(json.dumps(updated))
        with self.assertRaisesRegex(ValueError, 'integrity'):
            read_snapshot(self.snapshot)

    def test_snapshot_retention_preserves_current_previous_and_unrelated_files(self):
        with patch.dict('os.environ', {'DENTRO_CATALOG_GENERATIONS': '2'}):
            original = export_snapshot(self.repo, self.snapshot)
            unrelated = Path(self.snapshot).parent / 'other-file.json'
            unrelated.write_text('keep')
            item = Opportunity('1', 'Analista', 'Órgão', 'federal', 'published', 'confirmed_it',
                               'MG', 'clt', 'concurso', 'https://example.org/edital', details={'notice_id': '1/2026'})
            self.repo.put_reviewed_opportunity(item)
            second = export_snapshot(self.repo, self.snapshot)
            self.assertTrue(self.repo.put_reviewed_opportunity(replace(item, title='Analista de TI'),
                            expected_revision=second['items'][0]['revision']))
            latest = export_snapshot(self.repo, self.snapshot)
        self.assertFalse((Path(self.snapshot).parent / original['snapshot_file']).exists())
        self.assertTrue((Path(self.snapshot).parent / second['snapshot_file']).exists())
        self.assertEqual(read_snapshot(self.snapshot), latest)
        self.assertEqual(unrelated.read_text(), 'keep')

    def test_legacy_snapshot_is_upgraded_even_when_public_items_are_unchanged(self):
        original = export_snapshot(self.repo, self.snapshot)
        legacy = {key: original[key] for key in ('items', 'catalog_window', 'last_published_at')}
        Path(self.snapshot).write_text(json.dumps(legacy))
        migrated = export_snapshot(self.repo, self.snapshot)
        self.assertEqual(migrated['items'], legacy['items'])
        self.assertTrue(migrated['snapshot_id'])
        self.assertEqual(export_snapshot(self.repo, self.snapshot), migrated)


if __name__ == '__main__':
    unittest.main()
