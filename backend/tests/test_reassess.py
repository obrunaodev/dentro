from postgres_fixtures import PostgreSQLFixture as LocalRepository
from research_fixtures import configured_observation
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app.domain import Opportunity
from app.reassess import run_reassessment
from app.assessment import ASSESSMENT_VERSION


class ReassessmentTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = LocalRepository(str(Path(self.directory.name) / 'development.sqlite3'))

    def observation(self, number, version=2):
        text = (f'EDITAL Nº {number}/2026 — ABERTURA DO CONCURSO PÚBLICO. '
                'Cargo: Analista de Tecnologia da Informação. Regime celetista.')
        return configured_observation({'url': f'https://prefeitura.pbh.gov.br/contest-{number}', 'title': 'Concurso TI',
                'institution': 'Prefeitura de Belo Horizonte', 'diary_origin': {'act_url': f'https://example.org/act-{number}'},
                'assessment': {'version': version, 'category': 'review', 'auto_publish': False, 'missing': ['regime']},
                'documents': [{'url': f'https://prefeitura.pbh.gov.br/edital-{number}.pdf', 'sha256': f'original-hash-{number}',
                               'archive_key': f'bh/original-{number}', 'kind': 'edital', 'status': 'extracted',
                               'media_type': 'application/pdf', 'pages': [{'page': 1, 'text': text}]}]})

    def seed(self, observations, source='bh', mode=None):
        result = {'source': source, 'status': 'partial', 'checked_at': '2026-10-30T12:00:00Z'}
        if mode:
            result['collection_mode'] = mode
        with self.repo.connection() as db:
            run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                             (source, result['status'], result['checked_at'], json.dumps(result))).lastrowid
            db.executemany('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                           [(run, json.dumps(item, ensure_ascii=False)) for item in observations])
            ids = [row['id'] for row in db.execute('SELECT rowid AS id FROM source_observations WHERE run_id=? ORDER BY rowid', (run,))]
        return run, ids

    def test_repair_uses_archived_text_preserves_human_fields_and_does_not_rewrite_fetch_state(self):
        first, second = self.observation(1), self.observation(2)
        first['document_errors'] = [{'url': 'https://example.org/unavailable.pdf', 'error': 'Original failed request'}]
        original_run, ids = self.seed([first, second])
        self.repo.put_reviewed_opportunity(Opportunity('human', 'Título revisado', second['institution'], 'municipal', 'published',
            'confirmed_it', None, 'clt', 'concurso', second['documents'][0]['url'], observation_id=ids[1]))
        self.repo.record_source_run('bh', {'source': 'bh', 'status': 'failed', 'checked_at': '2026-10-31T12:00:00Z', 'observations': []})
        with self.repo.connection() as db:
            db.execute('INSERT INTO source_offsets(source_id,next_offset,generation,search_cursor) VALUES (?,?,?,?)',
                       ('bh', 7, 4, json.dumps({'page': 5})))
            db.execute('INSERT INTO source_document_retries VALUES (?,?,?,?,?,?,?)',
                       ('bh', 'https://example.org/unavailable.pdf', 3, '2026-11-01T12:00:00+00:00',
                        '2026-10-30T12:00:00+00:00', 'Original failed request', original_run))
            db.execute('INSERT INTO source_document_versions VALUES (?,?,?,?)',
                       ('bh', first['documents'][0]['url'], first['documents'][0]['sha256'], original_run))
        before_status = self.repo.source_status()
        before_checkpoint = self.repo.source_checkpoint('bh')
        result = run_reassessment(self.repo, batch_size=1)
        self.assertEqual(result['reclassified_observations'], 2)
        self.assertEqual(len(self.repo.catalog()), 2)
        self.assertEqual(self.repo.opportunity('human')['title'], 'Título revisado')
        self.assertEqual(self.repo.opportunity('human')['verification'], 'reviewed')
        self.assertEqual(self.repo.source_checkpoint('bh'), before_checkpoint)
        self.assertEqual(self.repo.source_status(), before_status)
        derived = [item for item in self.repo.source_runs() if item.get('collection_mode') == 'reclassification']
        self.assertEqual({item['reclassified_observation_id'] for item in derived}, set(ids))
        self.assertTrue(all(item['checked_at'] == '2026-10-30T12:00:00Z' and item['reprocessed_at'] for item in derived))
        original = self.repo.observation(ids[0])
        repaired = self.repo.source_observations(derived[1]['id'])[0]
        self.assertEqual(original['assessment']['version'], 2)
        self.assertEqual(repaired['assessment']['version'], ASSESSMENT_VERSION)
        self.assertEqual(repaired['documents'], original['documents'])
        self.assertEqual(repaired['diary_origin'], original['diary_origin'])
        self.assertEqual(run_reassessment(self.repo)['reclassified_observations'], 0)
        with self.repo.connection() as db:
            version = db.execute('SELECT run_id FROM source_document_versions').fetchone()
        self.assertEqual(version['run_id'], original_run)

    def test_repair_is_not_limited_by_the_500_observation_admin_page(self):
        observations = [self.observation(number) for number in range(501)]
        for item in observations:
            item['documents'][0]['pages'][0]['text'] = 'Resultado administrativo sem cargos informados.'
        self.seed(observations)
        self.assertEqual(run_reassessment(self.repo, batch_size=50)['reclassified_observations'], 501)
        self.assertEqual(run_reassessment(self.repo)['reclassified_observations'], 0)

    def test_history_current_rules_and_unextracted_documents_are_not_repaired(self):
        self.seed([self.observation(1)], source='history')
        self.seed([self.observation(2, version=ASSESSMENT_VERSION)])
        missing = self.observation(3)
        missing['documents'][0].update(status='extraction_failed', pages=[])
        self.seed([missing])
        self.seed([self.observation(4)], mode='reclassification')
        malformed = self.observation(5)
        malformed['documents'] = [None, 'invalid document', {'status': 'extracted', 'pages': [{'text': 123}]}]
        self.seed([malformed])
        self.assertEqual(run_reassessment(self.repo)['reclassified_observations'], 0)

    def test_bounded_invocations_resume_without_repeating_originals(self):
        self.seed([self.observation(number) for number in range(3)])
        self.assertEqual(run_reassessment(self.repo, limit=2)['reclassified_observations'], 2)
        self.assertEqual(run_reassessment(self.repo, limit=2)['reclassified_observations'], 1)
        self.assertEqual(run_reassessment(self.repo, limit=2)['reclassified_observations'], 0)

    def test_catalog_only_repairs_current_reference_without_processing_older_parent_copies(self):
        first, latest, unrelated = self.observation(1), self.observation(1), self.observation(2)
        latest['title'] = 'Nova consulta da mesma fonte'
        _, originals = self.seed([first, latest, unrelated])
        self.repo.put_reviewed_opportunity(Opportunity('human-current', 'Título humano preservado', latest['institution'],
            'municipal', 'published', 'confirmed_it', None, 'clt', 'concurso', latest['documents'][0]['url'],
            observation_id=originals[1]))
        with self.repo.connection() as db:
            db.execute('INSERT INTO source_offsets(source_id,next_offset,generation,search_cursor) VALUES (?,?,?,?)',
                       ('bh', 7, 4, json.dumps({'page': 5})))
        checkpoint, status = self.repo.source_checkpoint('bh'), self.repo.source_status()
        result = run_reassessment(self.repo, catalog_only=True, batch_size=1)
        self.assertEqual(result['reclassified_observations'], 1)
        repaired = [run for run in self.repo.source_runs() if run.get('collection_mode') == 'reclassification']
        self.assertEqual([run['reclassified_observation_id'] for run in repaired], [originals[1]])
        self.assertEqual(repaired[0]['checked_at'], '2026-10-30T12:00:00Z')
        self.assertEqual(self.repo.opportunity('human-current')['title'], 'Título humano preservado')
        self.assertEqual(self.repo.opportunity('human-current')['observation_id'], originals[1])
        self.assertEqual(self.repo.source_checkpoint('bh'), checkpoint)
        self.assertEqual(self.repo.source_status(), status)
        self.assertEqual(run_reassessment(self.repo, catalog_only=True)['reclassified_observations'], 0)
        self.assertEqual(run_reassessment(self.repo)['reclassified_observations'], 2)
        self.assertEqual(run_reassessment(self.repo)['reclassified_observations'], 0)

    def test_catalog_only_reaches_original_after_an_automatic_record_moves_to_derived_evidence(self):
        from app.assessment import assess_observation, automatic_opportunity
        original = self.observation(1)
        _, ids = self.seed([original, self.observation(2)])
        assessed = {**original, 'id': ids[0], 'assessment': assess_observation('bh', original)}
        candidate = automatic_opportunity('bh', assessed)
        self.assertIsNotNone(candidate)
        self.assertTrue(self.repo.put_reviewed_opportunity(candidate, automatic=True))
        checkpoint, status = self.repo.source_checkpoint('bh'), self.repo.source_status()
        self.assertEqual(run_reassessment(self.repo, catalog_only=True)['reclassified_observations'], 1)
        first_derived = self.repo.opportunity(candidate.id)['observation_id']
        self.assertNotEqual(first_derived, ids[0])
        upgraded_version = ASSESSMENT_VERSION + 1
        with patch('app.reassess.TARGET_VERSION', upgraded_version), patch('app.assessment.ASSESSMENT_VERSION', upgraded_version):
            self.assertEqual(run_reassessment(self.repo, catalog_only=True)['reclassified_observations'], 1)
            upgraded = self.repo.opportunity(candidate.id)['observation_id']
            self.assertNotEqual(upgraded, first_derived)
            self.assertEqual(self.repo.observation(upgraded)['assessment']['version'], upgraded_version)
            latest = next(run for run in self.repo.source_runs() if run.get('target_version') == upgraded_version)
            self.assertEqual(latest['reclassified_observation_id'], ids[0])
            self.assertEqual(latest['checked_at'], '2026-10-30T12:00:00Z')
            self.assertEqual(run_reassessment(self.repo, catalog_only=True)['reclassified_observations'], 0)
        self.assertEqual(self.repo.source_checkpoint('bh'), checkpoint)
        self.assertEqual(self.repo.source_status(), status)

    def test_previous_version_repair_marker_does_not_block_a_new_rules_upgrade(self):
        _, originals = self.seed([self.observation(1), self.observation(2, version=3)])
        with self.repo.connection() as db:
            summary = {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-30T12:00:00Z',
                       'collection_mode': 'reclassification', 'reclassified_observation_id': originals[0]}
            db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                       ('bh', 'partial', summary['checked_at'], json.dumps(summary)))
        self.assertEqual(run_reassessment(self.repo)['reclassified_observations'], 2)
        self.assertEqual(run_reassessment(self.repo)['reclassified_observations'], 0)

    def test_cached_cross_contest_documents_are_quarantined_without_changing_archives(self):
        current = self.observation(1)
        origin = {'act_isolated': True, 'act_url': 'https://example.org/act',
                  'notice_identifiers': [{'identifier': '1/2026'}]}
        current['diary_origin'] = origin
        current['notice_identifiers'] = origin['notice_identifiers']
        matched = current['documents'][0]
        matched['diary_origin'] = origin
        old = self.observation(2)['documents'][0]
        old['pages'][0]['text'] = old['pages'][0]['text'].replace('2/2026', '2/2015')
        old['diary_origin'] = origin
        unknown = {**old, 'url': 'https://example.org/unconfirmed.pdf', 'sha256': 'unknown',
                   'pages': [{'page': 1, 'text': 'Documento sem número de edital.'}]}
        current['documents'] = [matched, old, unknown]
        _, originals = self.seed([current])
        run_reassessment(self.repo)
        run = next(item for item in self.repo.source_runs() if item.get('target_version') == ASSESSMENT_VERSION)
        repaired = self.repo.source_observations(run['id'])[0]['documents']
        self.assertEqual(repaired[0]['notice_association']['status'], 'matched_notice')
        self.assertEqual(repaired[0]['diary_origin'], origin)
        for document, original in zip(repaired[1:], current['documents'][1:]):
            self.assertEqual(document['relationship'], 'unassociated')
            self.assertNotIn('diary_origin', document)
            self.assertEqual(document['discovery_origin'], origin)
            self.assertEqual(document['archive_key'], original['archive_key'])
            self.assertEqual(document['sha256'], original['sha256'])
        self.assertNotIn('notice_association', self.repo.observation(originals[0])['documents'][1])

    def test_newer_changed_unreadable_document_keeps_archived_qualification_in_review(self):
        original = self.observation(1)
        self.seed([original])
        current = {**original, 'documents': [{**original['documents'][0], 'sha256': 'new-unreadable-bytes',
                                            'status': 'extraction_failed', 'pages': []}]}
        self.repo.record_source_run('bh', {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                                         'observations': [current]})
        self.assertEqual(run_reassessment(self.repo)['reclassified_observations'], 1)
        self.assertEqual(self.repo.catalog(), [])
        self.assertTrue(self.repo.review_targets()[0]['requires_review'])
        self.assertEqual(self.repo.collection_coverage()['extracted_documents'], 0)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class CatalogOnlyPostgresTest(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        schema = 'test_reassess_' + uuid.uuid4().hex
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))

    def test_jsonb_catalog_reference_limits_reclassification_to_current_evidence(self):
        url = 'https://prefeitura.pbh.gov.br/current.pdf'
        observation = configured_observation({'url': url, 'title': 'Concurso TI', 'institution': 'Prefeitura de Belo Horizonte',
            'assessment': {'version': 2}, 'documents': [{'url': url, 'sha256': 'opening-fixture',
                'kind': 'edital', 'status': 'extracted', 'media_type': 'application/pdf',
                'pages': [{'page': 1, 'text': 'EDITAL Nº 01/2026 — ABERTURA DO CONCURSO PÚBLICO. '
                           'Cargo: Analista de Tecnologia da Informação. Regime celetista.'}]}]})
        with self.repo.connection() as db:
            result = {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-30T12:00:00Z'}
            run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                             ('bh', result['status'], result['checked_at'], json.dumps(result))).lastrowid
            ids = [db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                              (run, json.dumps(observation))).fetchone()['id'] for _ in range(2)]
        self.repo.put_reviewed_opportunity(Opportunity('current', 'Revisão humana', observation['institution'],
            'municipal', 'published', 'confirmed_it', None, 'clt', 'concurso', url, observation_id=ids[1]))
        self.assertEqual(run_reassessment(self.repo, catalog_only=True)['reclassified_observations'], 1)
        repaired = next(run for run in self.repo.source_runs() if run.get('collection_mode') == 'reclassification')
        self.assertEqual(repaired['reclassified_observation_id'], ids[1])
        self.assertEqual(repaired['checked_at'], result['checked_at'])
        self.assertEqual(self.repo.opportunity('current')['title'], 'Revisão humana')
        self.assertEqual(run_reassessment(self.repo, catalog_only=True)['reclassified_observations'], 0)
        self.assertEqual(run_reassessment(self.repo)['reclassified_observations'], 1)

    def test_jsonb_catalog_ancestry_upgrades_an_automatic_record_from_its_original(self):
        from app.assessment import assess_observation, automatic_opportunity
        observation = configured_observation({'url': 'https://prefeitura.pbh.gov.br/automatic.pdf', 'title': 'Concurso TI',
            'institution': 'Prefeitura de Belo Horizonte', 'assessment': {'version': 2}, 'documents': [{
                'url': 'https://prefeitura.pbh.gov.br/automatic.pdf', 'sha256': 'automatic-opening-fixture',
                'kind': 'edital', 'status': 'extracted', 'media_type': 'application/pdf',
                'pages': [{'page': 1, 'text': 'EDITAL Nº 03/2026 — ABERTURA DO CONCURSO PÚBLICO. '
                           'Cargo: Analista de Tecnologia da Informação. Regime celetista.'}]}]})
        with self.repo.connection() as db:
            result = {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-30T12:00:00Z'}
            run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                             ('bh', result['status'], result['checked_at'], json.dumps(result))).lastrowid
            original = db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                                  (run, json.dumps(observation))).fetchone()['id']
        candidate = automatic_opportunity('bh', {**observation, 'id': original,
                                                 'assessment': assess_observation('bh', observation)})
        self.assertIsNotNone(candidate)
        self.assertTrue(self.repo.put_reviewed_opportunity(candidate, automatic=True))
        self.assertEqual(run_reassessment(self.repo, catalog_only=True)['reclassified_observations'], 1)
        first = self.repo.opportunity(candidate.id)['observation_id']
        self.assertNotEqual(first, original)
        upgraded_version = ASSESSMENT_VERSION + 1
        with patch('app.reassess.TARGET_VERSION', upgraded_version), patch('app.assessment.ASSESSMENT_VERSION', upgraded_version):
            self.assertEqual(run_reassessment(self.repo, catalog_only=True)['reclassified_observations'], 1)
            upgraded = self.repo.opportunity(candidate.id)['observation_id']
            self.assertNotEqual(upgraded, first)
            self.assertEqual(self.repo.observation(upgraded)['assessment']['version'], upgraded_version)
            latest = next(run for run in self.repo.source_runs() if run.get('target_version') == upgraded_version)
            self.assertEqual(latest['reclassified_observation_id'], original)
            self.assertEqual(latest['checked_at'], result['checked_at'])
            self.assertEqual(run_reassessment(self.repo, catalog_only=True)['reclassified_observations'], 0)


if __name__ == '__main__':
    unittest.main()
