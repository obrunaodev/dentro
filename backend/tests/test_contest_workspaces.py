from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from collectors.registry import validate_source, register_targets
from app.contest_workspaces import record_workspace, document_priority
from app.workspace_identity import workspace_identity
from app.workspace_processing import dispatch_workspaces, processing_status
from app.workspace_views import known_concurso, preliminary_workspaces, workspace_timeline
from app.job_queue import JobQueue


class ContestWorkspaceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.repo = LocalRepository(str(self.root / 'test.db'))
        self.queue = JobQueue(self.repo)
        self.source = validate_source({'label': 'Official institution', 'url': 'https://official.example.org/concursos',
            'adapter': 'html', 'jurisdiction': 'state', 'branch': 'legislative', 'role': 'institution',
            'geography': {'jurisdiction': 'state', 'state': 'AA', 'municipality_id': None}, 'config': {}})
        register_targets([self.source])
        self.preferences = {'configured': True, 'scopes': ['state'], 'branches': ['legislative'],
            'states': [{'code': 'AA', 'name': 'Fixture state', 'cities': []}],
            'search_terms': ['concurso'], 'role_terms': ['informática']}

    def observation(self, number=1):
        return {'id': number, 'title': f'Concurso Público — Edital {number}/2026',
            'institution': 'Official institution', 'url': self.source['url'] + '/' + str(number),
            'published_at': '2026-11-02', 'excerpt': 'Concurso público para provimento de cargos efetivos.',
            'source_definition': self.source, 'geography': self.source['geography'],
            'documents': [{'url': f'https://official.example.org/edital-{number}-2026.pdf', 'kind': 'edital',
                           'archive_key': 'fixture/' + hashlib.sha256(str(number).encode()).hexdigest()}]}

    def record(self, observation):
        with self.repo.connection() as db:
            return record_workspace(db, self.source['id'], observation)

    def prepare(self, number):
        observation = self.observation(number)
        identity = self.record(observation)
        document = observation['documents'][0]
        key = 'extract:' + str(number)
        with self.repo.connection() as db:
            db.execute('INSERT INTO extraction_documents(archive_key,job_key,document,status,updated_at) VALUES (?,?,?,?,?)',
                       (document['archive_key'], key, json.dumps(document), 'pending', int(time.time())))
            db.execute('INSERT INTO workspace_triage VALUES (?,?,?,?)',
                       (document['archive_key'], json.dumps({'text': 'First page', 'engine': 'native'}), 'inspected', int(time.time())))
        return identity, document['archive_key'], key

    def test_concurso_is_visible_before_any_pdf_is_processed(self):
        identity = self.record(self.observation())
        result = preliminary_workspaces(self.repo, self.preferences)
        self.assertEqual([item['id'] for item in result['items']], [identity])
        item = result['items'][0]
        self.assertEqual(item['processing_status'], 'initial_inspection')
        self.assertEqual(item['eligibility']['status'], 'unconfirmed')
        self.assertFalse(item['profile_analysis_allowed'])

    def test_same_notice_and_official_url_share_one_workspace_across_searches(self):
        first = self.record(self.observation())
        other = {**self.observation(), 'id': 2}
        with self.repo.connection() as db:
            second = record_workspace(db, 'different-query', other)
        self.assertEqual(first, second)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM contest_workspaces').fetchone()['n'], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM workspace_publications').fetchone()['n'], 2)

    def test_different_editions_are_not_merged(self):
        self.assertNotEqual(self.record(self.observation(1)), self.record(self.observation(2)))

    def test_v2_does_not_hide_distinct_concursos_using_a_shared_gazette_url(self):
        item = {'id': 'new-workspace', 'ingestion_version': 2, 'source_url': 'https://official.example.org/gazette.pdf',
                'institution': None, 'institution_id': None, 'notice_id': None}
        catalog = [{'id': 'other-contest', 'source_url': item['source_url'], 'institution': 'Another institution',
                    'details': {'notice_id': '1/2026', 'institution_id': 'another-institution'}}]
        self.assertIsNone(known_concurso(item, [], catalog))
        item.update(institution='Same name', institution_id='correct-institution', notice_id='1/2026')
        self.assertIsNone(known_concurso(item, [], catalog))
        catalog[0]['details']['institution_id'] = 'correct-institution'
        self.assertEqual(known_concurso(item, [], catalog), catalog[0])

    def test_missing_issuer_uses_a_provisional_publisher_identity(self):
        observation = {**self.observation(), 'institution': None}
        identity = self.record(observation)
        item = preliminary_workspaces(self.repo, self.preferences)['items'][0]
        self.assertTrue(item['institution_unconfirmed'])
        refined = {**observation, 'assessment': {'details': {'issuer': {'name': 'Official institution'}, 'notice_id': '01/2026'}}}
        self.assertEqual(self.record(refined), identity)
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (identity,)).fetchone()['payload'])
        self.assertEqual(payload['notice_id'], '1/2026')
        self.assertFalse(payload['institution_unconfirmed'])

    def test_explicit_notice_evidence_merges_a_previous_provisional_url_record(self):
        observation = self.observation()
        provisional = self.record({**observation, 'institution': None})
        canonical = self.record({**observation, 'url': observation['url'] + '/opening'})
        self.assertNotEqual(provisional, canonical)
        self.assertEqual(self.record(observation), canonical)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT canonical_id FROM contest_workspaces WHERE id=?', (provisional,)).fetchone()['canonical_id'], canonical)
        self.assertEqual(len(preliminary_workspaces(self.repo, self.preferences)['items']), 1)

    def test_archives_unrelated_material_and_closed_concursos_are_not_discoveries(self):
        for changes in ({'title': 'Concursos', 'documents': []}, {'title': 'Pregão de informática'},
                        {'title': 'Concurso Público — Edital 1/2017'},
                        {'assessment': {'lifecycle': {'stage': 'finalized'}}},
                        {'excerpt': 'Processo seletivo simplificado'}, {'published_at': '2019-01-01'}):
            self.assertIsNone(workspace_identity(self.source['id'], {**self.observation(), **changes}))

    def test_authorization_without_roles_is_retained_as_unconfirmed(self):
        observation = {**self.observation(), 'title': 'Portaria de autorização',
                       'excerpt': 'Autoriza a realização de concurso público.'}
        result = workspace_identity(self.source['id'], observation)
        self.assertEqual(result['status'], 'authorized')
        self.assertEqual(result['eligibility']['status'], 'unconfirmed')

    def test_temporary_calls_and_results_do_not_create_a_new_concurso(self):
        temporary = {**self.observation(), 'title': 'Edital 02/2026 — Recrutamento para vagas temporárias de aprovados no concurso público'}
        self.assertIsNone(self.record(temporary))
        result = {**self.observation(), 'title': 'Resultado final do concurso público — Edital 1/2026'}
        self.assertIsNone(self.record(result))
        canonical = self.record(self.observation())
        self.assertEqual(self.record(result), canonical)
        with self.repo.connection() as db:
            item = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (canonical,)).fetchone()['payload'])
        self.assertEqual(item['title'], self.observation()['title'])

    def test_non_recruitment_competitions_are_not_concursos_and_highlights_are_removed(self):
        cultural = {**self.observation(), 'title': 'Edital do concurso de fotografia', 'excerpt': 'Concurso de fotografia aberto aos participantes.'}
        self.assertIsNone(self.record(cultural))
        observed = {**self.observation(), 'title': "<span class='highlight'>Concurso</span> Público — Edital 1/2026"}
        item = workspace_identity(self.source['id'], observed)
        self.assertEqual(item['title'], self.observation()['title'])

    def test_geography_and_power_bound_the_preliminary_view(self):
        self.record(self.observation())
        for changes in ({'branches': ['executive']}, {'states': [{'code': 'BB', 'name': 'Other', 'cities': []}]}, {'configured': False}):
            self.assertEqual(preliminary_workspaces(self.repo, {**self.preferences, **changes})['items'], [])

    def test_first_page_does_not_mark_the_entire_document_processed(self):
        identity, _, _ = self.prepare(1)
        item = preliminary_workspaces(self.repo, self.preferences, identity=identity)['items'][0]
        self.assertEqual(item['document_counts']['inspected'], 1)
        self.assertEqual(item['document_counts']['processed'], 0)
        self.assertEqual(item['processing_status'], 'processing_documents')

    def test_only_two_concursos_keep_deep_processing_slots_while_layout_is_pending(self):
        prepared = [self.prepare(number) for number in range(1, 4)]
        dispatch_workspaces(self.repo, self.queue, int(time.time()))
        with self.repo.connection() as db:
            active = [row['id'] for row in db.execute("SELECT id FROM contest_workspaces WHERE processing_state='active'")]
            self.assertEqual(len(active), 2)
            for identity, archive, _ in prepared:
                if identity in active:
                    db.execute("UPDATE extraction_documents SET status='waiting_layout' WHERE archive_key=?", (archive,))
        dispatch_workspaces(self.repo, self.queue, int(time.time()) + 30)
        with self.repo.connection() as db:
            self.assertEqual([row['id'] for row in db.execute("SELECT id FROM contest_workspaces WHERE processing_state='active'")], active)

    def test_completed_concurso_releases_a_processing_slot(self):
        prepared = [self.prepare(number) for number in range(1, 4)]
        dispatch_workspaces(self.repo, self.queue, int(time.time()))
        with self.repo.connection() as db:
            first = db.execute("SELECT id FROM contest_workspaces WHERE processing_state='active' LIMIT 1").fetchone()['id']
            archive = next(archive for identity, archive, _ in prepared if identity == first)
            db.execute("UPDATE extraction_documents SET status='extracted' WHERE archive_key=?", (archive,))
        dispatch_workspaces(self.repo, self.queue, int(time.time()) + 30)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT processing_state FROM contest_workspaces WHERE id=?', (first,)).fetchone()['processing_state'], 'finished')
            self.assertEqual(db.execute("SELECT COUNT(*) n FROM contest_workspaces WHERE processing_state='active'").fetchone()['n'], 2)

    def test_exhausted_dependencies_release_both_processing_slots(self):
        from app.processing_recovery import recover_processing
        prepared = [self.prepare(number) for number in range(1, 5)]
        dispatch_workspaces(self.repo, self.queue, int(time.time()))
        with self.repo.connection() as db:
            active = {row['id'] for row in db.execute("SELECT id FROM contest_workspaces WHERE processing_state='active'")}
        for identity, archive, _ in prepared:
            if identity not in active:
                continue
            with self.repo.connection() as db:
                db.execute("UPDATE extraction_documents SET status='waiting_layout' WHERE archive_key=?", (archive,))
            self.queue.enqueue('document_layout', 'expired:' + archive, {'archive_key': archive, 'pages': [1]}, max_attempts=1)
            layout = self.queue.claim(['document_layout'])
            with self.repo.connection() as db:
                db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (layout['id'],))
        self.queue.claim(['unrelated'])
        for _ in active:
            recovery = self.queue.claim(['processing_recovery'])
            self.assertEqual(recover_processing(self.repo, recovery)['status'], 'quarantined')
            self.queue.finish(recovery)
        dispatch_workspaces(self.repo, self.queue, int(time.time()) + 30)
        with self.repo.connection() as db:
            admitted = {row['id'] for row in db.execute("SELECT id FROM contest_workspaces WHERE processing_state='active'")}
        self.assertEqual(admitted, {identity for identity, _, _ in prepared} - active)

    def test_confirmed_closed_concurso_does_not_consume_processing_resources(self):
        from app.domain import Opportunity
        identity, _, key = self.prepare(1)
        self.repo.put_reviewed_opportunity(Opportunity('closed', 'Concurso TI', 'Official institution',
            'state', 'closed', 'confirmed_it', 'AA', 'statutory', 'concurso', self.observation()['url']))
        dispatch_workspaces(self.repo, self.queue, int(time.time()))
        self.assertIsNone(self.queue.get(key))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT processing_state FROM contest_workspaces WHERE id=?', (identity,)).fetchone()['processing_state'], 'excluded')

    def test_reopened_registration_restores_excluded_processing(self):
        from dataclasses import replace
        from datetime import datetime, timedelta, timezone
        from app.domain import Opportunity
        identity, _, key = self.prepare(1)
        closed = Opportunity('reopened', 'Concurso TI', 'Official institution',
            'state', 'closed', 'confirmed_it', 'AA', 'statutory', 'concurso', self.observation()['url'])
        self.repo.put_reviewed_opportunity(closed)
        dispatch_workspaces(self.repo, self.queue, int(time.time()))
        now = datetime.now(timezone.utc)
        updated = replace(closed, status='published', lifecycle={
            'registration_opens_at': (now - timedelta(days=1)).isoformat(),
            'registration_closes_at': (now + timedelta(days=1)).isoformat()})
        self.assertTrue(self.repo.put_reviewed_opportunity(updated, expected_revision=self.repo.opportunity(closed.id)['revision']))
        dispatch_workspaces(self.repo, self.queue, int(time.time()) + 120)
        self.assertIsNotNone(self.queue.get(key))
        with self.repo.connection() as db:
            row = db.execute('SELECT processing_state,payload FROM contest_workspaces WHERE id=?', (identity,)).fetchone()
        self.assertEqual(row['processing_state'], 'active')
        self.assertEqual(json.loads(row['payload'])['eligibility']['status'], 'eligible')

    def test_unknown_registration_does_not_restore_excluded_processing(self):
        from dataclasses import replace
        from app.domain import Opportunity
        identity, _, key = self.prepare(1)
        closed = Opportunity('unknown', 'Concurso TI', 'Official institution',
            'state', 'closed', 'confirmed_it', 'AA', 'statutory', 'concurso', self.observation()['url'])
        self.repo.put_reviewed_opportunity(closed)
        dispatch_workspaces(self.repo, self.queue, int(time.time()))
        self.assertTrue(self.repo.put_reviewed_opportunity(replace(closed, status='published'),
            expected_revision=self.repo.opportunity(closed.id)['revision']))
        dispatch_workspaces(self.repo, self.queue, int(time.time()) + 120)
        self.assertIsNone(self.queue.get(key))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT processing_state FROM contest_workspaces WHERE id=?', (identity,)).fetchone()['processing_state'], 'excluded')

    def test_reconciliation_preserves_redirected_aliases(self):
        from app.domain import Opportunity
        identity, _, _ = self.prepare(1)
        canonical = self.record(self.observation(2))
        self.repo.put_reviewed_opportunity(Opportunity('closed', 'Concurso TI', 'Official institution',
            'state', 'closed', 'confirmed_it', 'AA', 'statutory', 'concurso', self.observation()['url']))
        with self.repo.connection() as db:
            db.execute("UPDATE contest_workspaces SET processing_state='redirected',canonical_id=? WHERE id=?", (canonical, identity))
        dispatch_workspaces(self.repo, self.queue, int(time.time()))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT processing_state FROM contest_workspaces WHERE id=?', (identity,)).fetchone()['processing_state'], 'redirected')

    def test_existing_bulk_job_is_reused_for_the_concurso_instead_of_duplicated(self):
        _, archive, key = self.prepare(1)
        self.queue.enqueue('extraction', key, {'archive_key': archive})
        dispatch_workspaces(self.repo, self.queue, int(time.time()))
        self.assertEqual(self.queue.get(key)['kind'], 'contest_extraction')
        self.assertIsNotNone(self.queue.claim(['contest_extraction']))

    def test_retained_download_is_promoted_after_concurso_identification(self):
        observation = self.observation()
        self.queue.enqueue('document_links', 'already-queued', {'url': observation['documents'][0]['url']})
        self.record(observation)
        dispatch_workspaces(self.repo, self.queue, int(time.time()))
        self.assertEqual(self.queue.get('already-queued')['kind'], 'contest_download')

    def test_exams_are_inventoried_without_automatic_processing(self):
        observation = self.observation()
        observation['documents'].append({'url': 'https://official.example.org/prova.pdf', 'kind': 'exam'})
        identity = self.record(observation)
        with self.repo.connection() as db:
            exam = db.execute("SELECT priority FROM workspace_documents WHERE workspace_id=? AND kind='exam'", (identity,)).fetchone()
        self.assertEqual(exam['priority'], 0)

    def test_timeline_uses_publication_dates_and_keeps_unknown_dates_last(self):
        observation = self.observation();identity = self.record(observation)
        with self.repo.connection() as db:
            db.execute('INSERT INTO workspace_publications VALUES (?,?,?,?,?)', (identity, 'https://official.example.org/first', self.source['id'], 5, '01/10/2026'))
        timeline = workspace_timeline(self.repo, identity)
        self.assertEqual(timeline[0]['sort_date'], '2026-10-01')
        self.assertIsNone(timeline[-1]['sort_date'])

    def test_recovery_is_distinct_from_complete_processing(self):
        self.assertEqual(processing_status([{'priority': 90, 'archive_key': 'x', 'triage_status': 'inspected', 'extraction_status': 'waiting_vision'}]), 'recovery_needed')

    def test_triage_reads_only_one_page_and_keeps_full_extraction_pending(self):
        from app.workspace_triage import triage_document
        body = (Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/mg_two_pages.pdf').read_bytes()
        digest = hashlib.sha256(body).hexdigest(); key = 'fixture/' + digest
        path = self.root / 'source-archive' / key; path.parent.mkdir(parents=True); path.write_bytes(body)
        self.queue.enqueue('document_triage', 'triage', {'archive_key': key})
        job = self.queue.claim(['document_triage'])
        with patch.dict(os.environ, {'DENTRO_DATA_DIR': str(self.root), 'DENTRO_LAYOUT_DEVICE': 'cpu'}):
            result = triage_document(self.repo, job)
        self.assertEqual(result['inspected_pages'], 1)
        self.assertEqual(result['total_pages'], 2)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) n FROM document_processing').fetchone()['n'], 0)

    def test_cpu_preparation_does_not_claim_the_legacy_global_backlog(self):
        from app.worker import claim_preparation
        self.queue.enqueue('extraction', 'old', {'archive_key': 'fixture/' + 'a' * 64})
        self.queue.enqueue('contest_extraction', 'new', {'archive_key': 'fixture/' + 'b' * 64})
        with patch.dict(os.environ, {'DENTRO_CONTEST_FIRST': '1'}):
            self.assertEqual(claim_preparation(self.queue, 0)['job_key'], 'new')

    def test_vision_jobs_are_not_queued_when_agent_is_paused(self):
        from app.document_pipeline import _queue_vision_pages
        with patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '0'}):
            _queue_vision_pages(self.repo, {}, 'a' * 64, {}, [1])
        self.assertIsNone(self.queue.claim(['document_vision']))

    def test_legacy_backlog_does_not_block_the_bounded_foreground_budget(self):
        from app.storage_pressure import collection_pressure
        with self.repo.connection() as db:
            db.execute('INSERT INTO extraction_documents(archive_key,job_key,document,status,updated_at) VALUES (?,?,?,?,?)',
                       ('legacy/' + 'a' * 64, 'legacy', '{}', 'pending', int(time.time())))
        with patch.dict(os.environ, {'DENTRO_DATA_DIR': str(self.root), 'DENTRO_MAX_PENDING_DOCUMENTS': '1', 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0'}):
            self.assertTrue(collection_pressure(self.repo)['paused'])
            self.assertFalse(collection_pressure(self.repo, contest_only=True)['paused'])

    def test_api_requires_login_and_uses_the_authenticated_accounts_scope(self):
        from starlette.requests import Request
        with patch.dict(os.environ, {'DENTRO_DATA_DIR': str(self.root)}):
            from app import main
        self.record(self.observation())
        user = self.repo.create_user('owner', 'test-password')
        self.repo.set_region_preferences(user, self.preferences)
        token = self.repo.login('owner', 'test-password')
        request = Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})
        with patch.object(main, 'REPO', self.repo):
            self.assertEqual(len(main.discoveries(request)['items']), 1)
            with self.assertRaises(main.HTTPException) as error:
                main.discoveries(Request({'type': 'http', 'headers': []}))
            self.assertEqual(error.exception.status_code, 401)
            with patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '0'}):
                with self.assertRaises(main.HTTPException) as paused:
                    main.chat(main.ChatRequest(question='Cargos de TI'), request)
                self.assertEqual(paused.exception.status_code, 503)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PostgresContestWorkspaceTest(ContestWorkspaceTest):
    def setUp(self):
        import uuid
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        super().setUp()
        schema = 'test_workspaces_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
        self.queue = JobQueue(self.repo)

    def test_parallel_searches_create_one_workspace_for_one_concurso(self):
        from concurrent.futures import ThreadPoolExecutor
        def record(number):
            observation = {**self.observation(), 'url': self.observation()['url'] + '?search=' + str(number)}
            return self.record(observation)
        with ThreadPoolExecutor(max_workers=4) as pool:
            identities = list(pool.map(record, range(8)))
        self.assertEqual(len(set(identities)), 1)
