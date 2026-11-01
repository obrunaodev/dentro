import json
import os
from pathlib import Path
import tempfile
import unittest

from app.collection import configured_targets
from app.job_queue import JobQueue
from app.migrate_document_links import consolidate_links
from app.repository import LocalRepository
from collectors.registry import validate_source


class LinkMigrationTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(); self.addCleanup(directory.cleanup)
        self.repo = LocalRepository(str(Path(directory.name) / 'test.sqlite'))
        if os.environ.get('DENTRO_TEST_DATABASE_URL'):
            import uuid
            import psycopg
            from psycopg.conninfo import make_conninfo
            from app.postgres import PostgresRepository
            schema = 'test_migration_' + uuid.uuid4().hex
            base = os.environ['DENTRO_TEST_DATABASE_URL']
            with psycopg.connect(base, autocommit=True) as db:
                db.execute(f'CREATE SCHEMA {schema}')
            self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
        owner = self.repo.create_user('migration-test', 'test-password')
        self.repo.set_region_preferences(owner, {'scopes': ['state'], 'branches': ['executive'],
            'states': [{'code': 'MG', 'name': 'Minas Gerais', 'cities': []}],
            'search_terms': ['concurso'], 'role_terms': ['TI']})
        definition = validate_source({'label': 'Official publisher', 'url': 'https://publisher.example.org/',
            'adapter': 'html', 'jurisdiction': 'state', 'branch': 'executive', 'role': 'institution',
            'geography': {'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None},
            'config': {'include_root': True}, 'enabled': True})
        self.repo.set_collection_sources(owner, [definition])
        self.source = configured_targets(self.repo)[0]['id']
        self.queue = JobQueue(self.repo)

    def add_job(self, publication, parent, url):
        observation = {'url': publication, 'documents': [{'url': parent, 'status': 'extracted',
            'media_type': 'text/html', 'related_pages': [{'url': url, 'label': 'Edital'}]}]}
        with self.repo.connection() as db:
            result = db.execute("INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,'partial',?,'{}')",
                                (self.source, '2026-11-01T10:00:00Z'))
            row = db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                             (result.lastrowid, json.dumps(observation))).fetchone()
        self.queue.enqueue('document_links', 'documentlink:' + str(row['id']), {'source_id': self.source,
            'observation_id': row['id'], 'discovered_from': parent, 'url': url})

    def test_migration_is_repeatable_and_keeps_relationships_without_old_or_unrelated_jobs(self):
        root = 'https://publisher.example.org'
        for publication in ('/concurso/1', '/concurso/1', '/concurso/2'):
            self.add_job(root + publication, root + '/concursos/2026', root + '/edital.pdf')
        self.add_job(root + '/concurso/1', root + '/concursos', root + '/concurso-servidor-2010/editais')
        self.add_job(root + '/concurso/1', root + '/concursos', root + '/premio/edital-premio')
        preview = consolidate_links(self.repo)
        self.assertEqual(preview, {'legacy_jobs': 5, 'eligible_origins': 3, 'excluded_jobs': 2, 'fetches_queued': 0})
        self.assertEqual(consolidate_links(self.repo, apply=True)['fetches_queued'], 1)
        self.assertEqual(consolidate_links(self.repo, apply=True)['legacy_jobs'], 0)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM linked_resource_origins').fetchone()['n'], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) n FROM worker_jobs WHERE state='cancelled'").fetchone()['n'], 5)
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM source_observations').fetchone()['n'], 5)
