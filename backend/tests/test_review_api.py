from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
from postgres_fixtures import PostgreSQLFixture as LocalRepository
from research_fixtures import configured_observation, USER_CONTEXT
import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec('fastapi'), 'FastAPI is not installed')
class ReviewApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        with patch.dict(os.environ, {'DENTRO_DATA_DIR': self.temp.name}, clear=False):
            from app import main
        self.main = main
        # Exercise the real IBGE cache reader without depending on public HTTP availability.
        from app.regions import IBGEDirectory
        cache = Path(self.temp.name) / 'ibge'
        cache.mkdir()
        for name, items in (
            ('states', [{'id': 31, 'sigla': 'MG', 'nome': 'Minas Gerais'}]),
            ('cities-MG', [{'id': 3106200, 'nome': 'Belo Horizonte'}]),
        ):
            (cache / (name + '.json')).write_text(json.dumps({'fetched_at': time.time(), 'items': items}))
        for context in (
            patch.object(main, 'REGION_DIRECTORY', IBGEDirectory(cache)),
            patch('app.regions.urlopen', side_effect=AssertionError('API fixture must not call live IBGE')),
            patch.dict(os.environ, {'DENTRO_PROGRESSIVE_EXTRACTION': '0', 'DENTRO_PROGRESSIVE_PUBLICATION': '0'}),
        ):
            context.start()
            self.addCleanup(context.stop)
        self.repo = LocalRepository(str(Path(self.temp.name) / 'test.db'))
        from platform_fixtures import seed_registry
        seed_registry(self.repo, self.temp.name)
        repo_patch = patch.object(main, 'REPO', self.repo)
        repo_patch.start()
        self.addCleanup(repo_patch.stop)
        self.admin_id = self.repo.create_user('admin', '123456', 'admin')
        self.repo.set_region_preferences(self.admin_id, {'scopes': ['federal', 'state', 'municipal'], 'states': [
            {'code': 'MG', 'name': 'Minas Gerais', 'cities': [{'id': '3106200', 'name': 'Belo Horizonte'}]}],
            'branches': ['executive', 'legislative', 'judiciary'],
            'search_terms': USER_CONTEXT['search_terms'], 'role_terms': USER_CONTEXT['role_terms']})
        self.repo.set_collection_sources(self.admin_id, [{'label': 'Test publication', 'url': 'https://example.org/publications',
            'adapter': 'html', 'jurisdiction': 'state', 'branch': 'executive', 'role': 'gazette',
            'geography': {'jurisdiction': 'state', 'state': 'MG'}, 'config': {}}])
        from app.collection import configured_targets
        self.source_id = configured_targets(self.repo, self.admin_id)[0]['id']
        snapshot_patch = patch.object(main, 'SNAPSHOT_PATH', str(Path(self.temp.name) / 'catalog.json'))
        snapshot_patch.start()
        self.addCleanup(snapshot_patch.stop)
        admin_patch = patch.object(main, 'admin_user', return_value={'id': self.admin_id, 'role': 'admin'})
        admin_patch.start()
        self.addCleanup(admin_patch.stop)
        run = self.repo.record_source_run(self.source_id, {
            'source': self.source_id, 'status': 'partial', 'checked_at': '2026-01-01',
            'observations': [configured_observation({'title': 'Aviso', 'url': 'https://example.org/notice',
                              'documents': [{'url': 'https://example.org/amendment.pdf', 'sha256': 'abc',
                                             'kind': 'edital', 'media_type': 'application/pdf',
                                             'pages': [{'page': 1, 'text': 'EDITAL 1/2026 DE ABERTURA DE INSCRIÇÕES. '
                                                        'Concurso público para provimento de cargos.'}]}]})]})
        self.observation = self.repo.source_observations(run)[0]

    def consume(self, kind, collector=None):
        from app.job_queue import JobQueue
        from app.worker import process_job
        queue = JobQueue(self.repo)
        job = queue.claim([kind])
        self.assertIsNotNone(job)
        options = {} if collector is None else {'collector': collector}
        return process_job(self.repo, queue, job, self.main.SNAPSHOT_PATH, **options)

    def test_incremental_review_saves_without_rebuilding_the_catalog(self):
        with patch.dict(os.environ, {'DENTRO_INCREMENTAL_CATALOG': '1'}):
            result = self.request(jurisdiction='federal', state_code=None)
        self.assertTrue(result['catalog_pending'])
        self.assertFalse(Path(self.main.SNAPSHOT_PATH).exists())
        with self.repo.connection() as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM worker_jobs WHERE kind='catalog_project'").fetchone())

    def test_source_inventory_exposes_attachment_provenance_and_requires_admin(self):
        from fastapi import HTTPException
        manifest = self.main.source_inventory(self.observation['run_id'], None)
        self.assertEqual(manifest['source_id'], self.source_id)
        self.assertTrue(any(item['parent_url'] == 'https://example.org/notice'
                            for item in manifest['resources']))
        with self.assertRaises(HTTPException) as missing:
            self.main.source_inventory(999999, None)
        self.assertEqual(missing.exception.status_code, 404)
        with patch.object(self.main, 'admin_user', side_effect=HTTPException(status_code=403)), self.assertRaises(HTTPException):
            self.main.source_inventory(self.observation['run_id'], None)

    def request(self, **overrides):
        from fastapi import Response
        fields = dict(observation_id=self.observation['id'], title='Analista de TI', institution='Órgão',
                      jurisdiction='state', state_code='MG', status='published', role_status='confirmed_it', workplace='MG',
                      regime='statutory', selection_kind='concurso',
                      evidence_document_url='https://example.org/amendment.pdf')
        fields.update(overrides)
        return self.main.review(self.main.ReviewRequest(**fields), None, Response())

    def test_evidence_url_must_belong_to_observation(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as error:
            self.request(evidence_document_url='https://example.org/unrelated.pdf')
        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(self.repo.catalog(), [])

    def test_review_reports_when_an_old_notice_is_archived_instead_of_published(self):
        run = self.repo.record_source_run('bh', {'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-31',
            'observations': [configured_observation({'title': 'Edital 1/2019', 'url': 'https://example.org/old-contest', 'documents': [
                {'url': 'https://example.org/old-opening.pdf', 'status': 'extracted', 'media_type': 'application/pdf',
                 'sha256': 'old-opening', 'kind': 'edital', 'pages': [{'page': 1,
                    'text': 'EDITAL 1/2019, DE 1 DE JANEIRO DE 2019. ABERTURA DE INSCRIÇÕES. Concurso público.'}]}]})]})
        self.observation = self.repo.source_observations(run)[0]
        result = self.request(evidence_document_url='https://example.org/old-opening.pdf')
        self.assertFalse(result['catalog_included'])
        self.assertEqual(self.main.catalog()['items'], [])
        self.assertIsNotNone(self.repo.opportunity(result['id']))

    def test_retained_alias_id_opens_the_canonical_public_contest(self):
        from dataclasses import replace
        from app.domain import Opportunity
        from app.snapshot import export_snapshot
        item = Opportunity('canonical', 'Analista de TI', 'Órgão', 'state', 'published',
                           'confirmed_it', 'MG', 'statutory', 'concurso', 'https://example.org/edital.pdf',
                           details={'notice_id': '1/2026'})
        self.repo.put_reviewed_opportunity(item)
        self.repo.put_reviewed_opportunity(replace(item, id='retained-alias'))
        with self.repo.connection() as db:
            db.execute('INSERT INTO opportunity_aliases VALUES (?,?,?,?)',
                       ('retained-alias', 'canonical', '{}', '2026-10-31T12:00:00Z'))
            db.execute("UPDATE opportunities SET category='alias' WHERE id=?", ('retained-alias',))
        export_snapshot(self.repo, self.main.SNAPSHOT_PATH)
        self.assertEqual(self.main.catalog_item('retained-alias')['id'], 'canonical')
        documents = self.main.catalog_documents('retained-alias')
        self.assertEqual(documents['items'], [])
        self.assertEqual(documents, self.main.catalog_documents('canonical'))
        self.assertRegex(documents['evidence_revision'], r'^[a-f0-9]{64}$')

    def test_public_coverage_excludes_bootstrap_collector_cursors(self):
        from starlette.requests import Request
        progress = {'windows_completed': 1, 'windows_total': 52, 'complete': False,
                    'collector_cursor': {'listing_cache': 'dou/internal-archive'}}
        with self.repo.connection() as db:
            db.execute('INSERT INTO source_offsets(source_id,next_offset,generation,search_cursor) VALUES (?,?,?,?)',
                       ('backfill:' + self.source_id, 0, 1, json.dumps(progress)))
        anonymous = self.main.collection_coverage()
        self.assertEqual(anonymous['sources'], [])
        self.assertEqual(anonymous['gaps'], [])
        self.assertEqual(anonymous['configured_sources'], 0)
        self.assertNotIn('Test publication', json.dumps(anonymous))
        token = self.repo.login('admin', '123456')
        request = Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})
        coverage = self.main.collection_coverage(request)
        source = next(source for source in coverage['sources'] if source['source_id'] == self.source_id)
        self.assertEqual(source['backfill']['windows_completed'], 1)
        self.assertNotIn('collector_cursor', source['backfill'])
        self.assertEqual(coverage['unique_publications'], 1)
        self.assertEqual(coverage['published_contests'], 0)

    def test_snapshot_stage_updates_at_deadline_without_refetch_or_fake_source_freshness(self):
        from datetime import datetime
        from app.lifecycle import refresh_lifecycle
        from app.domain import Opportunity
        from app.snapshot import export_snapshot, read_snapshot
        item = Opportunity('timed', 'Concurso BCB', 'Banco Central do Brasil', 'federal', 'published',
                           'confirmed_it', 'DF', 'statutory', 'concurso', 'https://example.org/opening.pdf',
                           details={'notice_id': '1/2026'},
                           lifecycle={'registration_opens_at': '2026-10-01T09:00:00-03:00',
                                      'registration_closes_at': '2026-10-31T17:00:00-03:00'})
        self.repo.put_reviewed_opportunity(item)
        original = export_snapshot(self.repo, self.main.SNAPSHOT_PATH)
        for hour, stage in (('16:59', 'registration_open'), ('17:01', 'registration_closed')):
            now = datetime.fromisoformat(f'2026-10-31T{hour}:00-03:00')
            class Clock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return now.astimezone(tz) if tz else now.replace(tzinfo=None)
            with patch('app.lifecycle.datetime', Clock):
                result = self.main.catalog()
            # The active catalog excludes expired registration; retained details remain readable.
            if stage == 'registration_closed':
                self.assertEqual(result['items'], [])
            else:
                self.assertEqual(result['items'][0]['lifecycle']['stage'], stage)
                self.assertEqual(result['items'][0]['search_aliases'], [])
            self.assertEqual(result['last_published_at'], original['last_published_at'])
        self.assertEqual(read_snapshot(self.main.SNAPSHOT_PATH), original)

    def test_exam_date_advances_snapshot_stage_without_refetch_or_claiming_homologation(self):
        from datetime import datetime
        from app.domain import Opportunity
        from app.lifecycle import refresh_lifecycle
        from app.snapshot import export_snapshot, read_snapshot
        item = Opportunity('exam-day', 'Concurso de TI', 'Órgão', 'state', 'closed',
                           'confirmed_it', 'MG', 'statutory', 'concurso', 'https://example.org/edital.pdf',
                           details={'notice_id': '1/2026'},
                           lifecycle={'exam_date': '2026-10-31', 'exam_completion_confirmed': False,
                                      'finalization_confirmed': False})
        self.repo.put_reviewed_opportunity(item)
        original = export_snapshot(self.repo, self.main.SNAPSHOT_PATH)
        for at, expected in [('2026-11-01T02:59:59+00:00', 'registration_closed'),
                             ('2026-11-01T03:00:00+00:00', 'registration_closed')]:
            now = datetime.fromisoformat(at)
            with patch('app.main.refresh_lifecycle', side_effect=lambda data: refresh_lifecycle(data, now)):
                response = self.main.catalog()
            self.assertEqual(response['items'], [])
            retained = self.main.catalog_item('exam-day')
            self.assertEqual(retained['lifecycle']['stage'], expected)
            self.assertFalse(retained['lifecycle']['finalization_confirmed'])
            self.assertEqual(response['last_published_at'], original['last_published_at'])
        self.assertEqual(read_snapshot(self.main.SNAPSHOT_PATH), original)

    def test_catalog_ages_out_between_exports_without_changing_the_stored_snapshot(self):
        from datetime import datetime
        from app.domain import Opportunity
        from app.lifecycle import BRAZIL
        from app.snapshot import export_snapshot, read_snapshot

        class CatalogClock(datetime):
            at = datetime(2026, 10, 31, 12, tzinfo=BRAZIL)

            @classmethod
            def now(cls, tz=None):
                return cls.at.astimezone(tz) if tz else cls.at.replace(tzinfo=None)

        url = 'https://example.org/opening-2021.pdf'
        run = self.repo.record_source_run('bh', {
            'source': 'bh', 'status': 'partial', 'checked_at': '2026-10-31T10:00:00Z',
            'observations': [configured_observation({'url': url, 'title': 'Edital 1/2021', 'documents': [
                {'url': url, 'kind': 'edital', 'media_type': 'application/pdf', 'status': 'extracted',
                 'sha256': 'opening-2021-fixture',
                 'pages': [{'page': 1, 'text': 'EDITAL 1/2021, DE 31 DE OUTUBRO DE 2021. '
                            'ABERTURA DE INSCRIÇÕES. Concurso público para provimento de cargos.'}]}]})]})
        observation = self.repo.source_observations(run)[0]
        item = Opportunity('rolling-window', 'Analista de TI', 'Órgão', 'state', 'published',
                           'confirmed_it', 'MG', 'statutory', 'concurso', url, observation['id'],
                           details={'notice_id': '1/2021'})
        self.repo.put_reviewed_opportunity(item)
        with patch('app.catalog_window.datetime', CatalogClock):
            original = export_snapshot(self.repo, self.main.SNAPSHOT_PATH)
            self.assertEqual(original['items'][0]['source_checked_at'], '2026-10-31T10:00:00Z')
            CatalogClock.at = datetime(2026, 11, 1, 12, tzinfo=BRAZIL)
            response = self.main.catalog()
            self.assertEqual(response['items'], [])
            self.assertEqual(response['last_published_at'], original['last_published_at'])
            self.assertIsNotNone(self.repo.opportunity(item.id))
        self.assertEqual(read_snapshot(self.main.SNAPSHOT_PATH), original)

    def test_update_rejects_stale_revision_and_keeps_evidence(self):
        from fastapi import HTTPException
        first = self.request()
        item = self.repo.public_records()[0]
        self.assertEqual(item['source_url'], 'https://example.org/amendment.pdf')
        updated = self.request(opportunity_id=first['id'], expected_revision=item['revision'],
                               registration_deadline='2026-02-15')
        self.assertEqual(updated['registration_deadline'], '2026-02-15')
        with self.assertRaises(HTTPException) as error:
            self.request(opportunity_id=first['id'], expected_revision=item['revision'],
                         registration_deadline='2026-03-15')
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.repo.catalog()[0]['registration_deadline'], '2026-02-15')

    def test_chat_accepts_the_full_official_library_above_100_documents(self):
        ids = [f'official-{number}' for number in range(175)]
        body = self.main.ChatRequest(question='Qual conteúdo?', official_document_ids=ids)
        self.assertEqual(body.official_document_ids, ids)

    def test_chat_uses_collected_pages_and_rejects_unrelated_official_ids(self):
        from fastapi import HTTPException
        run = self.repo.record_source_run('bh', {
            'source': 'bh', 'status': 'partial', 'checked_at': '2026-01-02',
            'observations': [configured_observation({'title': 'Aviso', 'url': 'https://example.org/notice', 'documents': [
                {'url': 'https://example.org/amendment.pdf', 'sha256': 'abc', 'status': 'extracted',
                 'pages': [{'page': 7, 'text': 'EDITAL 1/2026 DE ABERTURA DE INSCRIÇÕES.\n'
                            'Conteúdo oficial da prova de TI'}]}]})]})
        self.observation = self.repo.source_observations(run)[0]
        item = self.request()
        user_id = self.repo.create_user('reader', 'test')
        materials = self.main.catalog_documents(item['id'])['items']
        self.assertEqual(materials[0]['extracted_pages'], 1)
        self.assertNotIn('pages', materials[0])
        def assistant(question, documents, **settings):
            self.assertEqual(documents[0]['pages'][0]['page'], 7)
            self.assertEqual(documents[0]['pages'][0]['text'], 'EDITAL 1/2026 DE ABERTURA DE INSCRIÇÕES.\n'
                                                            'Conteúdo oficial da prova de TI')
            return {'answer': 'Resposta [1]', 'citations': [{'document_id': documents[0]['id'], 'page': 7}]}
        with patch.object(self.main, 'current_user', return_value={'id': user_id}), \
                patch.object(self.main, 'answer_question', side_effect=assistant):
            reply = self.main.chat(self.main.ChatRequest(question='Qual conteúdo?', opportunity_id=item['id'],
                                   official_document_ids=[materials[0]['id']]), None)
            self.assertEqual(reply['citations'][0]['source_url'], 'https://example.org/amendment.pdf')
            with self.assertRaises(HTTPException) as error:
                self.main.chat(self.main.ChatRequest(question='Qual conteúdo?', opportunity_id=item['id'],
                               official_document_ids=['unrelated']), None)
            self.assertEqual(error.exception.status_code, 404)

    def test_history_request_resumes_saved_document_progress(self):
        item = self.request(status='authorized')
        self.repo.save(self.admin_id, item['id'])
        page = 'https://example.org/history'
        def history(focus, **state):
            expected = 0 if not calls else 8
            self.assertEqual(state['linked_document_offsets'].get(page, 0), expected)
            calls.append(state)
            return {'source': 'history', 'status': 'partial', 'checked_at': '2026-01-01T00:00:00Z',
                    'limitation': 'bounded history', 'focus_opportunity_id': focus['id'], 'sweep_complete': False,
                    'document_batch': {'next_offset': 0}, 'observations': [
                        configured_observation({'url': page, 'title': 'Provas', 'focus_opportunity_id': focus['id'], 'documents': [],
                         'linked_document_batch': {'next_offset': 8}})]}
        calls = []
        with patch('app.worker.collect_history', side_effect=history):
            body = self.main.HistoryRequest(opportunity_id=item['id'])
            self.main.fetch_exam_history(body, None)
            self.assertEqual(self.consume('history'), 'succeeded')
            self.main.fetch_exam_history(body, None)
            self.assertEqual(self.consume('history'), 'succeeded')
        self.assertEqual(len(calls), 2)

    def test_history_requires_this_users_subscription_before_collecting(self):
        from fastapi import HTTPException
        item = self.request(status='authorized')
        other_user = self.repo.create_user('other', 'test')
        self.repo.save(other_user, item['id'])
        body = self.main.HistoryRequest(opportunity_id=item['id'])
        result = {'source': 'history', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                  'limitation': 'bounded history', 'observations': []}
        with patch('app.worker.collect_history', return_value=result) as collector:
            with self.assertRaises(HTTPException) as error:
                self.main.fetch_exam_history(body, None)
            self.assertEqual(error.exception.status_code, 403)
            collector.assert_not_called()
            self.repo.save(self.admin_id, item['id'])
            self.main.fetch_exam_history(body, None)
            collector.assert_not_called()
            self.assertEqual(self.consume('history'), 'succeeded')
            collector.assert_called_once()

    def test_history_rejects_saved_opportunity_with_unconfirmed_registration(self):
        from fastapi import HTTPException
        item = self.request()
        self.repo.save(self.admin_id, item['id'])
        with self.assertRaises(HTTPException) as error:
            self.main.fetch_exam_history(self.main.HistoryRequest(opportunity_id=item['id']), None)
        self.assertEqual(error.exception.status_code, 409)

    def test_admin_can_reapprove_suppressed_automatic_record(self):
        from app.domain import Opportunity
        hidden = Opportunity('hidden', 'Analista de TI', 'Órgão', 'state', 'published', 'confirmed_it',
                             'MG', 'statutory', 'concurso', 'https://example.org/amendment.pdf',
                             observation_id=self.observation['id'], verification='automatic_evidence', requires_review=True)
        self.assertTrue(self.repo.put_reviewed_opportunity(hidden))
        self.assertEqual(self.repo.catalog(), [])
        target = self.main.review_targets(None)['items'][0]
        self.assertEqual(target['id'], hidden.id)
        repaired = self.request(opportunity_id=target['id'], expected_revision=target['revision'])
        self.assertEqual(repaired['id'], hidden.id)
        self.assertEqual(self.repo.catalog()[0]['id'], hidden.id)

    def test_refresh_requests_fresh_historical_window_with_validated_bounds(self):
        def collector(source, **options):
            self.assertEqual(source, self.source_id)
            self.assertTrue(options['force_refresh'])
            self.assertEqual(options['lookback_days'], 365)
            self.assertEqual(options['document_limit'], 3)
            return {'source': source, 'status': 'failed', 'checked_at': '2026-01-01', 'observations': []}
        response = self.main.refresh(self.main.RefreshRequest(source_id=self.source_id, lookback_days=365), None)
        self.assertTrue(response['queued'])
        self.assertEqual(self.consume('collection', collector), 'retry')
        self.assertEqual(self.repo.source_runs()[0]['observations_count'], 0)
        with self.assertRaises(ValueError):
            self.main.RefreshRequest(source_id=self.source_id, lookback_days=1831)

    def test_progressive_refresh_fetches_inventory_without_downloading_documents(self):
        def collector(source, **options):
            self.assertEqual(source, self.source_id)
            self.assertTrue(options['inventory_only'])
            self.assertTrue(options['force_refresh'])
            self.assertEqual(options['document_limit'], 0)
            self.assertEqual(options['lookback_days'], 365)
            return {'source': source, 'status': 'failed', 'checked_at': '2026-11-01T00:00:00Z', 'observations': []}
        with patch.dict(os.environ, {'DENTRO_PROGRESSIVE_EXTRACTION': '1'}):
            self.main.refresh(self.main.RefreshRequest(source_id=self.source_id, lookback_days=365), None)
            self.assertEqual(self.consume('collection', collector), 'retry')
        self.assertEqual(self.repo.source_runs()[0]['observations_count'], 0)
        self.assertTrue(self.repo.pending_collection_refreshes())

    def test_refresh_and_history_return_persisted_unicode_safe_summaries(self):
        import json
        from starlette.responses import JSONResponse
        item = self.request(status='authorized')
        self.repo.save(self.admin_id, item['id'])
        def result(source, focus_id=None):
            return {'source': source, 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                    'limitation': 'Fonte com texto\ud800 normalizado', 'focus_opportunity_id': focus_id,
                    'observations': [configured_observation({'url': 'https://example.org/unicode', 'title': 'Concurso',
                                      'documents': [{'url': 'https://example.org/edital.pdf', 'sha256': 'original',
                                                     'pages': [{'page': 1, 'text': 'raw\x00body\ud800 literal\\u0000'}]}]})]}
        reply = self.main.refresh(self.main.RefreshRequest(source_id=self.source_id), None)
        self.assertTrue(json.loads(JSONResponse(reply).body)['queued'])
        self.assertEqual(self.consume('collection', lambda source, **state: result(source)), 'succeeded')
        stored = self.repo.source_runs()[0]
        self.assertTrue(stored['text_normalization'])
        self.assertEqual(stored['observations_count'], 1)
        self.assertNotIn('pages', JSONResponse(reply).body.decode())
        with patch('app.worker.collect_history', side_effect=lambda focus, **state: result('history', focus['id'])):
            history = self.main.fetch_exam_history(self.main.HistoryRequest(opportunity_id=item['id']), None)
            self.assertEqual(self.consume('history'), 'succeeded')
        self.assertTrue(json.loads(JSONResponse(history).body)['queued'])
        self.assertTrue(self.repo.source_runs()[0]['text_normalization'])
        self.assertNotIn('raw', JSONResponse(history).body.decode())

    def test_development_admin_login_is_explicitly_gated_and_sets_a_session(self):
        from fastapi import HTTPException, Response
        with patch.dict(os.environ, {'DENTRO_AUTO_ADMIN': '0'}):
            with self.assertRaises(HTTPException) as error:
                self.main.development_login(Response())
            self.assertEqual(error.exception.status_code, 404)
        with patch.dict(os.environ, {'DENTRO_AUTO_ADMIN': '1'}), patch.object(self.main, 'BOOTSTRAP_PASSWORD', '123456'):
            response = Response()
            self.assertEqual(self.main.development_login(response), {'username': 'admin'})
            self.assertIn('dentro_session=', response.headers['set-cookie'])
            self.assertIn('HttpOnly', response.headers['set-cookie'])


    def test_chat_metadata_citations_link_to_the_contest_source(self):
        item = self.request()
        def assistant(question, documents, **settings):
            index = next(document for document in documents if document['id'].startswith('contest-'))
            return {'answer': 'Dados registrados [1]', 'citations': [{'document_id': index['id'], 'page': 'dados oficiais'}]}
        from starlette.requests import Request
        token = self.repo.login('admin', '123456')
        request = Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})
        with patch.object(self.main, 'answer_question', side_effect=assistant):
            reply = self.main.chat(self.main.ChatRequest(question='Qual órgão?', opportunity_id=item['id']), request)
        self.assertEqual(reply['citations'][0]['source_url'], 'https://example.org/amendment.pdf')
