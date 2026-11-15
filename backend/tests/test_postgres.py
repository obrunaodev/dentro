from app.legacy_sqlite import LegacySQLiteRepository
from research_fixtures import configured_observation
import os
import json
import tempfile
import unittest
from dataclasses import asdict, replace
import uuid
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch

from app.domain import Opportunity


def _restore_legacy_snapshot(path, filename):
    # Restore saved rows only. Running today's worker against SQLite would test a
    # removed runtime, rather than whether an old artifact can still be imported.
    snapshot = json.loads((Path(__file__).parent / 'fixtures' / filename).read_text())
    with LegacySQLiteRepository(str(path)).connection() as db:
        for table, contents in snapshot['tables'].items():
            columns = ','.join(contents['columns'])
            values = ','.join('?' for _ in contents['columns'])
            if table == 'documents':
                # Relocate this synthetic backup's document root into the test directory.
                index = contents['columns'].index('path')
                for row in contents['rows']:
                    row[index] = str(path.parent / Path(row[index]).name)
            db.executemany(f'INSERT INTO {table} ({columns}) VALUES ({values})', contents['rows'])
    return snapshot['expected']


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PostgresIntegrationTest(unittest.TestCase):
    def test_collection_inventory_commits_with_checkpoint_on_postgres(self):
        result = {'source': 'configured-source', 'status': 'partial', 'checked_at': '2026-11-01T12:00:00Z',
            'sweep_complete': False, 'document_batch': {'next_offset': 1},
            'observations': [{'url': 'https://publisher.org.br/contest', 'title': 'Concurso público',
                'document_inventory': [{'url': 'https://publisher.org.br/notice.pdf', 'kind': 'edital'}]}]}
        before = self.repo.source_checkpoint('configured-source')
        run_id = self.repo.record_source_run('configured-source', result, expected_checkpoint=before)
        self.assertEqual(self.repo.source_checkpoint('configured-source')['offset'], 1)
        with self.repo.connection() as db:
            manifest = json.loads(db.execute('SELECT payload FROM collection_manifests WHERE run_id=?',
                                            (run_id,)).fetchone()['payload'])
            self.assertEqual(manifest['pending_download_urls'], ['https://publisher.org.br/notice.pdf'])
        result['observations'][0]['document_inventory'][0]['url'] = 'https://127.0.0.1/private'
        with self.assertRaises(ValueError):
            self.repo.record_source_run('configured-source', result,
                                        expected_checkpoint=self.repo.source_checkpoint('configured-source'))
        self.assertEqual(self.repo.source_checkpoint('configured-source')['generation'], 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) AS n FROM collection_manifests').fetchone()['n'], 1)

    def setUp(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        schema = 'test_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.url = make_conninfo(base, options=f'-csearch_path={schema}')
        self.repo = PostgresRepository(self.url)

    def test_shared_geography_reads_operational_territories_without_seed_dataset_copy(self):
        from reference_data import classification_states, classification_municipalities
        state = {'id': 31, 'sigla': 'MG', 'nome': 'Minas Gerais'}
        city = {'id': '3106200', 'name': 'Belo Horizonte', 'state': 'MG'}
        with self.repo.connection() as db:
            db.execute('INSERT INTO registry_territories(id,kind,state,payload) VALUES (?,?,?,?)',
                       ('31', 'state', 'MG', json.dumps(state)))
            db.execute('INSERT INTO registry_territories(id,kind,state,payload) VALUES (?,?,?,?)',
                       (city['id'], 'municipal', 'MG', json.dumps(city)))
        with patch.dict(os.environ, {'DATABASE_URL': self.url}):
            self.assertEqual(classification_states(), [{'code': 'MG', 'name': 'Minas Gerais'}])
            self.assertEqual(classification_municipalities(), [city])

    def test_overdue_lease_recovery_precedes_fresh_priority_work(self):
        from app.job_queue import JobQueue, LeaseLost
        now = [1000]
        queue = JobQueue(self.repo, lambda: now[0])
        queue.enqueue('collection', 'history', {}, priority=0)
        previous = queue.claim(['collection'], lease_seconds=120)
        now[0] += 300
        queue.enqueue('collection', 'daily', {}, priority=100)
        recovered = queue.claim(['collection'])
        self.assertEqual(recovered['id'], previous['id'])
        self.assertEqual(recovered['attempts'], 2)
        with self.assertRaises(LeaseLost):
            queue.finish(previous)
        queue.finish(recovered)
        self.assertEqual(queue.claim(['collection'])['job_key'], 'daily')

    def test_public_authorization_rows_are_isolated_and_searchable_on_postgres(self):
        workbook = 'https://www.gov.br/gestao/autorizacoes.xlsx'
        observations = [configured_observation({'title': 'Portaria MGI 1/2026', 'institution': institution,
            'url': workbook, 'workbook_url': workbook, 'sheet': 'Autorizações', 'row': str(index),
            'excerpt': 'Cargos: não informado. Tipo: Concurso Público.'}, 'federal', 'authorization')
            for index, institution in enumerate(('Banco Central do Brasil', 'Agência Nacional de Proteção de Dados'), 2)]
        self.repo.record_source_run('mgi', {'source': 'mgi', 'status': 'partial',
            'checked_at': '2026-10-31T12:00:00Z', 'observations': observations})
        records = self.repo.public_records()
        self.assertEqual(len(records), 2)
        for item in records:
            self.assertEqual(len(self.repo.opportunity_observations(item['id'])), 1)
            self.assertEqual(item['lifecycle']['stage'], 'authorized')
            self.assertEqual(item['search_aliases'], [])

    def test_exact_text_aliases_preserve_ownership_and_do_not_resurrect_on_postgres(self):
        from app.assessment import assess_observation, automatic_opportunity
        from app.notice_reconciliation import reconcile_exact_notices, undo_exact_notice_alias
        text = ('EDITAL Nº 01/2026 — ABERTURA DO CONCURSO PÚBLICO. '
                'Cargo: Analista de Tecnologia da Informação. Regime celetista.')
        for identifier, body in (('z-earliest', text), ('a-later', '\n '.join(text.split()))):
            observation = configured_observation({'url': 'https://prefeitura.pbh.gov.br/' + identifier, 'title': 'Edital TI',
                'institution': 'Prefeitura de Belo Horizonte', 'documents': [{
                    'url': 'https://prefeitura.pbh.gov.br/' + identifier + '.pdf', 'sha256': identifier,
                    'status': 'extracted', 'kind': 'edital', 'media_type': 'application/pdf',
                    'pages': [{'page': 1, 'text': body}]}]})
            observation['assessment'] = assess_observation('bh', observation)
            with self.repo.connection() as db:
                run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                                 ('bh', 'partial', '2026-10-31T12:00:00Z', '{}')).lastrowid
                observed = db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                                      (run, json.dumps(observation))).fetchone()['id']
                item = replace(automatic_opportunity('bh', {**observation, 'id': observed}), id=identifier)
                payload = json.dumps(asdict(item))
                db.execute("INSERT INTO opportunities VALUES (?,?,'confirmed')", (identifier, payload))
                db.execute('INSERT INTO opportunity_versions(opportunity_id,payload,category,recorded_at) VALUES (?,?,?,?)',
                           (identifier, payload, 'confirmed', '2026-10-31T12:00:00Z'))
                self.repo._link_opportunity_evidence(db, identifier, observed, 'primary', self.repo._notice_proof('bh', observation))
        alice = self.repo.create_user('alice', 'first')
        bob = self.repo.create_user('bob', 'second')
        self.repo.save(alice, 'z-earliest')
        self.repo.save(bob, 'a-later')
        self.assertTrue(self.repo.has_subscribers('a-later'))
        self.assertEqual(len(reconcile_exact_notices(self.repo)['aliased']), 1)
        self.assertEqual(self.repo.saved(bob), ['z-earliest'])
        self.assertTrue(self.repo.has_subscribers('z-earliest'))
        self.assertEqual(self.repo.canonical_opportunity_id('a-later'), 'z-earliest')
        self.repo.record_source_run('bh', {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-31T12:01:00Z',
                                         'observations': [observation]})
        self.assertEqual([item['id'] for item in self.repo.catalog()], ['z-earliest'])
        self.assertEqual(self.repo.opportunity('a-later')['category'], 'alias')
        with self.repo.connection() as db:
            saved = db.execute('SELECT opportunity_id FROM saved WHERE user_id=?', (bob,)).fetchone()
        self.assertEqual(saved['opportunity_id'], 'a-later')
        self.assertTrue(undo_exact_notice_alias(self.repo, 'a-later')['restored'])
        self.assertEqual(self.repo.saved(bob), ['a-later'])

    def test_coverage_dedup_and_backfill_checkpoints_use_real_jsonb_projection(self):
        from app.scheduler import run_backfill_once
        from datetime import date
        observation = {'url': 'https://example.org/edition#act-1', 'parent_url': 'https://example.org/edition',
                       'title': 'Publicação oficial', 'act_isolated': True, 'contest_key': 'issuer:notice:1',
                       'diary_origin': {'act_url': 'https://example.org/edition#act-1'}}
        result = {'source': 'mg', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                  'observations': [observation]}
        self.repo.record_source_run('mg', result)
        repeated = self.repo.record_source_run('mg', result)
        self.assertEqual(self.repo.source_run(repeated)['deduplicated_observations_count'], 1)
        enriched = {**observation, 'documents': [{'url': 'https://example.org/edital.pdf', 'sha256': 'original',
                                                'status': 'extracted'}]}
        self.repo.record_source_run('mg', {**result, 'observations': [enriched]})
        def collector(source, **arguments):
            return {**result, 'observations': [], 'document_batch': {'next_offset': 10},
                    'search_batch': {'listing_complete': True, 'next_cursor': arguments['search_cursor']}}
        run_backfill_once(self.repo, 'mg', collector, date(2026, 10, 31))
        self.assertEqual(self.repo.source_checkpoint('mg')['generation'], 0)
        self.assertEqual(self.repo.source_checkpoint('backfill:mg')['offset'], 10)
        coverage = self.repo.collection_coverage()
        self.assertEqual(coverage['unique_publications'], 1)
        self.assertEqual(coverage['isolated_acts'], 1)
        self.assertEqual(coverage['unique_documents'], 1)
        self.assertEqual(coverage['extracted_documents'], 1)
        self.assertEqual(coverage['identified_contests'], 1)
        self.assertEqual(coverage['sources'][0]['backfill']['anchor_date'], '2026-10-31')
        self.assertNotIn('collection_mode', self.repo.source_status()[0]['last_attempt'])

    def test_single_parse_coverage_preserves_nested_and_absent_metadata(self):
        observations = [
            {'url': 'https://official.example/one', 'contest_key': 'notice:one', 'act_isolated': False,
             'diary_origin': {'act_url': 'https://official.example/one#act', 'act_isolated': True},
             'assessment': {'fields': {'role_status': 'confirmed_it'}, 'category': 'review',
                            'missing': ['role_context']}, 'excerpt': 'Publication body. ' * 10000},
            {'url': 'https://official.example/two', 'assessment': None}]
        run = self.repo.record_source_run('publisher', {'status': 'partial',
            'checked_at': '2026-11-01T00:00:00Z', 'observations': []})
        with self.repo.connection() as db:
            for observation in observations:
                db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?)',
                           (run, json.dumps(observation)))
            rows = list(self.repo._coverage_publications(db))
        self.assertEqual(rows[0]['act_isolated'], 'false')
        self.assertEqual(rows[0]['origin_isolated'], 'true')
        self.assertEqual(rows[0]['role_status'], 'confirmed_it')
        self.assertEqual(json.loads(rows[0]['missing']), ['role_context'])
        self.assertIsNone(rows[1]['missing'])
        self.assertIsNone(rows[1]['contest_key'])
        coverage = self.repo.collection_coverage()
        self.assertEqual(coverage['unique_publications'], 2)
        self.assertEqual(coverage['isolated_acts'], 1)
        self.assertEqual(coverage['confirmed_it_leads'], 0)
        self.assertEqual(coverage['review_reasons'], {'role_context': 1})

    def test_current_schema_startup_does_not_wait_for_backup_read_locks(self):
        import psycopg
        from concurrent.futures import ThreadPoolExecutor
        from app.postgres import PostgresRepository
        with psycopg.connect(self.url) as blocker:
            blocker.execute('LOCK TABLE source_offsets IN ACCESS SHARE MODE')
            with ThreadPoolExecutor(max_workers=1) as pool:
                ready = pool.submit(PostgresRepository, self.url)
                try:
                    self.assertIsInstance(ready.result(timeout=3), PostgresRepository)
                finally:
                    blocker.rollback()

    def test_schema_change_updates_the_marker_after_initialization(self):
        from app.postgres import PostgresRepository
        with self.repo.connection() as db:
            original = db.execute('SELECT fingerprint FROM application_schema_state').fetchone()['fingerprint']
            db.execute("UPDATE application_schema_state SET fingerprint='previous-schema'")
        PostgresRepository(self.url)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT fingerprint FROM application_schema_state').fetchone()['fingerprint'], original)

    def test_completed_child_epoch_uses_persisted_run_on_postgres(self):
        result = {'source': 'mg', 'status': 'partial', 'checked_at': '2026-10-30T12:00:00Z',
                  'document_batch': {'next_offset': 0}, 'observations': [
                      {'url': 'https://example.org/completed', 'linked_document_batch': {'next_offset': 0}},
                      {'url': 'https://example.org/pending', 'linked_document_batch': {'next_offset': 8}}]}
        self.repo.record_source_run('mg', result, expected_checkpoint=self.repo.source_checkpoint('mg'))
        self.assertEqual(self.repo.linked_document_offsets('mg', since='2026-10-31'), {'https://example.org/pending': 8})
        self.assertEqual(len(self.repo.linked_document_offsets('mg')), 2)

    def test_exact_opening_provenance_and_manual_fields_survive_sqlite_migration(self):
        from app.migrate_sqlite import migrate
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            expected = _restore_legacy_snapshot(path / 'old.sqlite3', 'legacy-migration-opening.json')
            original = (path / 'old.sqlite3').read_bytes()
            counts = migrate(path / 'old.sqlite3', self.url, path, '/data')
            self.assertEqual(counts['opportunity_evidence'], 2)
            self.assertEqual((path / 'old.sqlite3').read_bytes(), original)
        identity, document = expected['opportunity_id'], expected['document']
        self.assertEqual(len(self.repo.catalog()), 1)
        self.assertEqual(self.repo.catalog()[0]['title'], 'Revisão humana')
        self.assertEqual(self.repo.catalog()[0]['verification'], 'reviewed')
        self.assertEqual(self.repo.saved(expected['saved_user_id']), [identity])
        observations = self.repo.opportunity_observations(identity)
        self.assertEqual([row['id'] for row in observations], expected['observation_ids'])
        self.assertTrue(all(row['documents'] == [document] for row in observations))
        self.assertEqual([row['id'] for row in self.repo.opportunity_history(identity)], expected['version_ids'])
        self.repo.record_source_run('bh_dom', {'source': 'bh_dom', 'status': 'partial', 'checked_at': '2026-10-31T12:01:00Z',
            'observations': [configured_observation({'title': 'Ato posterior', 'institution': 'Prefeitura de Belo Horizonte',
                              'url': 'https://dom-web.pbh.gov.br/edition#act-2', 'documents': [document]})]})
        self.assertEqual(len(self.repo.catalog()), 1)
        self.assertEqual(self.repo.catalog()[0]['title'], 'Revisão humana')
        self.assertEqual(len(self.repo.opportunity_observations(identity)), 3)

    def test_extracted_nul_and_surrogates_persist_through_real_jsonb_indexes(self):
        text = 'Concurso\x00público; invalid\ud800; literal \\u0000.'
        result = {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                  'observations': [configured_observation({'title': 'Original notice', 'url': 'https://prefeitura.pbh.gov.br/notice',
                                    'documents': [{'url': 'https://prefeitura.pbh.gov.br/edital.pdf',
                                                   'sha256': 'immutable-original-hash', 'archive_key': 'bh/immutable-original',
                                                   'status': 'extracted', 'pages': [{'page': 1, 'text': text}]}]})]}
        run = self.repo.record_source_run('bh', result)
        observation = self.repo.source_observations(run)[0]
        document = observation['documents'][0]
        self.assertEqual(document['pages'][0]['text'], 'Concurso\ufffdpúblico; invalid\ufffd; literal \\u0000.')
        self.assertEqual(document['sha256'], 'immutable-original-hash')
        self.assertEqual(document['archive_key'], 'bh/immutable-original')
        self.assertEqual(document['text_normalization']['nul_replacements'], 1)
        self.assertEqual(document['text_normalization']['unpaired_surrogate_replacements'], 1)
        self.assertEqual(self.repo.source_runs()[0]['text_normalization'], observation['text_normalization'])
        self.assertEqual(result['observations'][0]['documents'][0]['pages'][0]['text'], text)

    def test_review_pages_use_stable_cursors_on_postgres(self):
        from app.review_pages import observation_page
        self.repo.record_source_run('bh', {'source': 'bh', 'status': 'partial', 'checked_at': '2026-01-01',
            'observations': [{'title': str(number), 'url': 'https://example.org/' + str(number)} for number in range(7)]})
        first = observation_page(self.repo, limit=4)
        second = observation_page(self.repo, before_id=first['next_cursor'], limit=4)
        self.assertEqual([item['title'] for item in first['items'] + second['items']], ['6', '5', '4', '3', '2', '1', '0'])
        self.assertIsNone(second['next_cursor'])

    def test_automatic_evidence_and_independent_document_retries(self):
        geography = {'jurisdiction': 'municipal', 'state': 'MG', 'municipality_id': '3106200'}
        definition = {'label': 'Fonte oficial do assinante', 'url': 'https://prefeitura.pbh.gov.br/concurso',
                      'jurisdiction': 'municipal', 'branch': 'executive', 'role': 'institution',
                      'adapter': 'html', 'geography': geography, 'path_prefix': '/', 'config': {}}
        result = {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                  'document_batch': {'next_offset': 2}, 'search_batch': {'next_cursor': {'page': 2}},
                  'observations': [configured_observation({'title': 'Analista de TI — Edital', 'url': 'https://prefeitura.pbh.gov.br/concurso',
                                    'institution': 'Prefeitura de Belo Horizonte',
                                    'linked_document_batch': {'next_offset': 8},
                                    'document_errors': [{'url': 'https://prefeitura.pbh.gov.br/unavailable.pdf', 'error': 'HTTP 503'}],
                                    'documents': [{'url': 'https://prefeitura.pbh.gov.br/edital.pdf',
                                                   'status': 'extracted', 'sha256': 'first', 'kind': 'edital',
                                                   'evidence': [{'page': 1, 'passage': 'Concurso Público. Cargo: Analista de TI'},
                                                                {'page': 2, 'passage': 'Regime celetista. Inscrições até 17/11/2099'}]}]})]}
        result['observations'][0].update(source_definition=definition, geography=geography)
        self.repo.record_source_run('bh', result, expected_checkpoint=self.repo.source_checkpoint('bh'))
        self.assertEqual(self.repo.source_checkpoint('bh'), {'offset': 2, 'generation': 1, 'search_cursor': {'page': 2}})
        self.assertEqual(self.repo.linked_document_offsets('bh'), {result['observations'][0]['url']: 8})
        pending = self.repo.pending_observations('bh')
        self.assertEqual(pending[0]['url'], result['observations'][0]['url'])
        self.assertNotIn('documents', pending[0])
        self.assertNotIn('assessment', pending[0])
        self.assertEqual(len(self.repo.document_retry_after('bh', datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc))), 1)
        item = self.repo.public_records()[0]
        self.assertEqual(item['verification'], 'automatic_evidence')
        self.assertEqual(item['evidence']['role_status'][0]['page'], 1)
        self.assertEqual(len(self.repo.opportunity_observations(item['id'])), 1)
        result['observations'][0]['document_errors'] = []
        self.repo.record_source_run('bh', result)
        self.assertEqual(len(self.repo.opportunity_observations(item['id'])), 2)
        self.assertEqual(self.repo.public_records()[0]['revision'], item['revision'])
        self.repo.record_source_run('history', {'source': 'history', 'status': 'partial', 'checked_at': '2026-10-31',
                                                'focus_opportunity_id': item['id'], 'sweep_complete': False,
                                                'document_batch': {'next_offset': 0},
                                                'observations': [{'title': 'Prova similar', 'url': 'https://example.org/exam',
                                                                  'focus_opportunity_id': item['id'], 'relationship': 'similar'}]},
                                    expected_checkpoint=self.repo.source_checkpoint('history'))
        self.assertEqual(len(self.repo.opportunity_observations(item['id'])), 3)
        self.assertEqual(self.repo.history_sweeps()[0]['focus_opportunity_id'], item['id'])
        subscriber = self.repo.create_user('history-subscriber', 'test')
        self.repo.set_region_preferences(subscriber, {'scopes': ['municipal'], 'branches': ['executive'],
            'search_terms': ['concurso público'], 'role_terms': ['Analista de TI'], 'states': [
                {'code': 'MG', 'name': 'Minas Gerais', 'cities': [{'id': '3106200', 'name': 'Belo Horizonte'}]}]})
        self.repo.set_collection_sources(subscriber, [definition])
        self.repo.save(subscriber, item['id'])
        from app.scheduler import run_history_due
        with tempfile.TemporaryDirectory() as directory:
            def history_collector(focus, **state):
                return {'source': 'history', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                        'focus_opportunity_id': focus['id'], 'sweep_complete': True,
                        'document_batch': {'next_offset': 0}, 'observations': []}
            result = run_history_due(self.repo, str(Path(directory) / 'catalog.json'), history_collector,
                                     datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc))
            self.assertEqual(len(result), 1)
            self.assertTrue(self.repo.history_sweeps()[0]['sweep_complete'])

    def test_persistence_and_document_changes(self):
        alice = self.repo.create_user('alice', 'password')
        bob = self.repo.create_user('bob', 'password')
        token = self.repo.login('alice', 'password')
        self.assertEqual(self.repo.session_user(token)['id'], alice)
        self.repo.set_profile(alice, 'private')
        self.assertEqual(self.repo.get_profile(bob), '')
        result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-01-01',
                  'observations': [configured_observation({'url': 'https://example.org', 'title': 'Notice', 'documents': [
                      {'url': 'https://example.org/a.pdf', 'sha256': 'first'}]})]}
        run = self.repo.record_source_run('dou', result)
        obs = self.repo.source_observations(run)[0]
        item = Opportunity('first', 'Analista', 'Órgão', 'state', 'published', 'confirmed_it',
                           'MG', 'clt', 'concurso', 'https://example.org', observation_id=obs['id'])
        self.assertTrue(self.repo.put_reviewed_opportunity(item))
        self.assertTrue(self.repo.put_reviewed_opportunity(replace(item, title='Analista de TI'), expected_revision=self.repo.public_records()[0]['revision']))
        self.assertEqual([version['payload']['title'] for version in self.repo.opportunity_history('first')],
                         ['Analista', 'Analista de TI'])
        self.assertEqual(len(self.repo.public_records()[0]['history']), 2)
        self.assertFalse(self.repo.put_reviewed_opportunity(item, expected_revision=0))
        self.assertEqual(self.repo.catalog()[0]['title'], 'Analista de TI')
        offset_result = {'source': 'dou', 'status': 'partial', 'checked_at': '2026-01-01',
                         'observations': [], 'document_batch': {'next_offset': 3}}
        initial = self.repo.source_checkpoint('dou')
        self.repo.record_source_run('dou', offset_result, expected_checkpoint=initial)
        current = self.repo.source_checkpoint('dou')
        self.repo.record_source_run('dou', {**offset_result, 'document_batch': {'next_offset': 0}}, expected_checkpoint=current)
        self.repo.record_source_run('dou', offset_result, expected_checkpoint=initial)
        self.assertEqual(self.repo.source_checkpoint('dou'), {'offset': 0, 'generation': 2, 'search_cursor': None})
        self.assertTrue(self.repo.save(alice, 'first'))
        self.assertEqual(self.repo.saved(bob), [])
        self.repo.add_document(alice, 'doc', 'PDF', '/tmp/a.pdf')
        self.assertFalse(self.repo.set_pages(bob, 'doc', []))
        self.assertEqual(self.repo.documents(bob), [])
        self.repo.record_source_run('dou', result)
        result['observations'][0]['documents'] = []
        self.repo.record_source_run('dou', result)
        result['observations'][0]['documents'] = [{'url': 'https://example.org/a.pdf', 'sha256': 'second'}]
        self.repo.record_source_run('dou', result)
        self.assertEqual([change['change'] for change in self.repo.source_changes()], ['changed', 'new'])
        self.assertEqual(self.repo.source_changes()[0]['previous_sha256'], 'first')
        self.assertEqual(self.repo.source_status()[0]['last_success']['status'], 'partial')
        self.assertEqual(self.repo.public_records()[0]['source_checked_at'], '2026-01-01')

    def test_migration_preserves_ids_and_refuses_nonempty_target(self):
        from app.migrate_sqlite import migrate
        from app.postgres import PostgresRepository
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            expected = _restore_legacy_snapshot(path / 'old.sqlite3', 'legacy-migration-account.json')
            original = (path / 'old.sqlite3').read_bytes()
            user, token = expected['user_id'], expected['session_token']
            counts = migrate(path / 'old.sqlite3', self.url, path, '/data')
            copied = PostgresRepository(self.url)
            self.assertEqual(counts['source_observations'], 2)
            self.assertEqual(copied.session_user(token)['id'], user)
            self.assertEqual(copied.get_profile(user), 'profile')
            self.assertEqual(copied.document_path(user, 'doc'), '/data/doc.pdf')
            self.assertEqual(copied.public_records()[0]['source_checked_at'], '2026-01-01T00:00:00Z')
            self.assertEqual(copied.saved(user), [expected['opportunity_id']])
            self.assertEqual([row['id'] for row in copied.source_observations()], list(reversed(expected['observation_ids'])))
            self.assertEqual(copied.source_checkpoint('dou'), expected['source_checkpoint'])
            self.assertEqual(copied.linked_document_offsets('dou'), expected['linked_document_offsets'])
            self.assertEqual(copied.discovery_cursors('dou'), expected['discovery_cursors'])
            now = datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc)
            self.assertEqual(copied.document_retry_after('dou', now), expected['document_retry_after'])
            self.assertGreater(copied.create_user('bob', 'password'), user)
            with self.assertRaisesRegex(ValueError, 'must be empty'):
                migrate(path / 'old.sqlite3', self.url, path, '/data')
            self.assertTrue(copied.user_exists('bob'))
            self.assertEqual((path / 'old.sqlite3').read_bytes(), original)

    def test_legacy_import_rolls_back_partial_rows_and_can_retry(self):
        from app.migrate_sqlite import migrate
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'old.sqlite3'
            expected = _restore_legacy_snapshot(source, 'legacy-migration-account.json')
            original = source.read_bytes()
            wrong_root = Path(directory) / 'unrelated'
            wrong_root.mkdir()
            with self.assertRaisesRegex(ValueError, 'Document path outside source root'):
                migrate(source, self.url, wrong_root, '/data')
            with self.repo.connection() as db:
                for table in ('users', 'sessions', 'opportunities', 'saved', 'source_runs',
                              'source_observations', 'source_offsets', 'source_document_retries'):
                    self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0, table)
            self.assertEqual(source.read_bytes(), original)
            migrate(source, self.url, directory, '/data')
            self.assertEqual(self.repo.saved(expected['user_id']), [expected['opportunity_id']])
            self.assertEqual(self.repo.document_path(expected['user_id'], 'doc'), '/data/doc.pdf')
            self.assertEqual(source.read_bytes(), original)
