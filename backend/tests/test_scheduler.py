from postgres_fixtures import PostgreSQLFixture as LocalRepository
import tempfile
import json
import unittest
from datetime import date, datetime, timedelta, timezone
from threading import Event
import time
from pathlib import Path
from unittest.mock import patch

from app.collection import configured_targets
from app.domain import Opportunity
from app.history_context import history_research
from app.scheduler import (CollectionWorker, initial_backfill, next_check_at, run_backfill_once,
                           run_due, run_history_due, _run_source, _backfill_due)
from platform_fixtures import seed_registry


class SchedulerTest(unittest.TestCase):
    def test_completed_metadata_listing_stays_daily_while_documents_are_pending(self):
        result = {'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                  'metadata_only': True, 'sweep_complete': False,
                  'search_batch': {'listing_complete': True, 'next_cursor': None}}
        self.assertEqual(next_check_at(result), datetime(2026, 11, 1, 12, tzinfo=timezone.utc))
        result['search_batch']['next_cursor'] = {'page': 2}
        self.assertEqual(next_check_at(result), datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc))

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = LocalRepository(str(Path(self.directory.name) / 'test.sqlite'))
        seed_registry(self.repo,self.directory.name)
        user = self.repo.create_user('reader', 'test')
        self.reader = user
        self.repo.set_region_preferences(user, {'scopes': ['federal', 'state', 'municipal'],
            'branches': ['executive', 'legislative', 'judiciary'], 'search_terms': ['concurso público'],
            'role_terms': ['Analista de Tecnologia da Informação'], 'states': [
            {'code': 'MG', 'name': 'Minas Gerais', 'cities': [{'id': '3106200', 'name': 'Belo Horizonte'}]}]})
        definitions = []
        for label, jurisdiction, branch, role in (
                ('federal-acts', 'federal', 'executive', 'gazette'),
                ('authorizations', 'federal', 'executive', 'authorization'),
                ('state-acts', 'state', 'judiciary', 'gazette'),
                ('city-acts', 'municipal', 'legislative', 'gazette')):
            definitions.append({'label': label, 'url': 'https://publisher.example.org/' + label, 'adapter': 'html',
                'jurisdiction': jurisdiction, 'branch': branch, 'role': role,
                'geography': {'jurisdiction': jurisdiction, 'state': None if jurisdiction == 'federal' else 'MG',
                              'municipality_id': '3106200' if jurisdiction == 'municipal' else None},
                'allowed_hosts': ['publisher.example.org'], 'path_prefix': '/', 'config': {}, 'enabled': True})
        self.repo.set_collection_sources(user, definitions)
        targets = {item['label']: item['id'] for item in configured_targets(self.repo)}
        self.source_ids = list(targets.values())
        self.primary, self.secondary, self.state_source = (targets[label] for label in ('federal-acts', 'city-acts', 'state-acts'))
        self.snapshot = str(Path(self.directory.name) / 'catalog.json')

    def result(self, source, **extra):
        return {'source': source, 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z',
                'observations': [], 'document_batch': {'next_offset': 0}, **extra}

    def history_subscriber(self):
        subscriber = self.repo.create_user('subscriber', 'test')
        self.repo.set_region_preferences(subscriber, self.repo.get_region_preferences(self.reader))
        self.repo.set_collection_sources(subscriber, self.repo.get_collection_sources(self.reader))
        return subscriber

    def history_contest(self, identity):
        self.repo.put_reviewed_opportunity(Opportunity(identity, 'Analista de Tecnologia da Informação', 'Órgão',
            'state', 'published', 'confirmed_it', 'MG', 'clt', 'concurso', 'https://publisher.example.org/' + identity,
            details={'geography': {'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None}, 'branch': 'judiciary'}))
        return next(item for item in self.repo.public_records() if item['id'] == identity)

    def test_seeded_scheduler_uses_database_policy_after_restart(self):
        for source in self.source_ids:
            self.repo.record_source_run(source,self.result(source,sweep_complete=True))
        original_checkpoint=self.repo.source_checkpoint(self.primary)
        original_preferences=self.repo.get_region_preferences(self.reader)
        original_targets={item['label']:item for item in configured_targets(self.repo)}
        with self.repo.connection() as db:
            row=db.execute("SELECT payload FROM reference_datasets WHERE name='it_research.json'").fetchone()
            policy=json.loads(row['payload'])
            policy['gazette_queries'].append('ato de provimento efetivo')
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='it_research.json'",(json.dumps(policy),))
        calls=[]

        def collector(source,**arguments):
            calls.append(source)
            return self.result(source,sweep_complete=True)

        with patch('reference_data._read_file',side_effect=AssertionError('Runtime read a seed file')):
            restarted=LocalRepository(self.repo.path)
            targets=configured_targets(restarted)
            run_due(restarted,self.snapshot,collector,datetime(2026,10,31,12,1,tzinfo=timezone.utc))
        gazettes=[item for item in targets if item['role']=='gazette']
        self.assertEqual(set(calls),{item['id'] for item in gazettes})
        self.assertEqual(len(gazettes),3)
        for item in gazettes:
            self.assertCountEqual(item['research_context']['search_terms'],policy['gazette_queries'])
            self.assertNotEqual(item['id'],original_targets[item['label']]['id'])
        self.assertEqual(restarted.get_region_preferences(self.reader),original_preferences)
        self.assertEqual(restarted.source_checkpoint(self.primary),original_checkpoint)
        self.assertEqual({item['id'] for item in targets if item['role']!='gazette'},
                         {item['id'] for item in original_targets.values() if item['role']!='gazette'})

    def test_new_database_still_requires_explicit_registry_import(self):
        from app.source_registry import RegistryNotInitialized
        empty=LocalRepository(str(Path(self.directory.name)/'unseeded.sqlite'))
        owner=empty.create_user('unseeded-reader','test')
        empty.set_region_preferences(owner,self.repo.get_region_preferences(self.reader))
        empty.set_collection_sources(owner,self.repo.get_collection_sources(self.reader))
        with self.assertRaises(RegistryNotInitialized):configured_targets(empty)
        seed_registry(empty,self.directory.name)
        self.assertEqual(len(configured_targets(empty)),len(self.source_ids))

    def test_completed_sources_wait_daily_and_incomplete_sweeps_resume_in_one_minute(self):
        completed = self.result(self.primary)
        self.assertEqual(next_check_at(completed), datetime(2026, 11, 1, 12, tzinfo=timezone.utc))
        self.assertEqual(next_check_at({**completed, 'document_batch': {'next_offset': 3}}),
                         datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(next_check_at({**completed, 'search_batch': {'next_cursor': {'page': 2}}}),
                         datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(next_check_at({**completed, 'status': 'failed'}),
                         datetime(2026, 10, 31, 13, tzinfo=timezone.utc))

    def test_only_pending_source_runs_again_and_receives_durable_state(self):
        for source in self.source_ids:
            result = self.result(source)
            if source == self.primary:
                result['document_batch']['next_offset'] = 3
                result['search_batch'] = {'next_cursor': {'page': 2}}
            self.repo.record_source_run(source, result, expected_checkpoint=self.repo.source_checkpoint(source))
        calls = []

        def collector(source, **arguments):
            calls.append((source, arguments))
            return self.result(source)

        run_due(self.repo, self.snapshot, collector, datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc))
        self.assertEqual([call[0] for call in calls], [self.primary])
        self.assertEqual(calls[0][1]['document_offset'], 3)
        self.assertEqual(calls[0][1]['search_cursor'], {'page': 2})
        self.assertEqual(calls[0][1]['document_retry_after'], {})
        self.assertEqual(calls[0][1]['linked_document_offsets'], {})
        self.assertEqual(calls[0][1]['discovery_cursors'], {})
        self.assertEqual(calls[0][1]['pending_observations'], [])
        calls.clear()
        run_due(self.repo, self.snapshot, collector, datetime(2026, 10, 31, 12, 2, tzinfo=timezone.utc))
        self.assertEqual(calls, [])

    def test_document_backoff_wakes_a_completed_source_when_retry_is_due(self):
        for source in self.source_ids:
            result = self.result(source)
            if source == self.primary:
                result['observations'] = [{'url': 'https://www.in.gov.br/article', 'document_errors': [
                    {'url': 'https://www.in.gov.br/edital.pdf', 'error': 'HTTP 503'}]}]
            self.repo.record_source_run(source, result)
        calls = []

        def collector(source, **arguments):
            calls.append(source)
            return self.result(source)

        run_due(self.repo, self.snapshot, collector, datetime(2026, 10, 31, 12, 14, tzinfo=timezone.utc))
        self.assertEqual(calls, [])
        run_due(self.repo, self.snapshot, collector, datetime(2026, 10, 31, 12, 15, tzinfo=timezone.utc))
        self.assertEqual(calls, [self.primary])

    def test_history_sweeps_resume_each_focus_after_restart_and_stop_when_complete(self):
        subscriber = self.history_subscriber()
        for focus in ('first', 'second'):
            item = self.history_contest(focus)
            self.repo.save(subscriber, focus)
            research = history_research(self.repo, item, subscriber)
            result = self.result('history', focus_opportunity_id=focus, sweep_complete=False, requested_as_of='2026-10-31',
                                 history_research_key=research['history_research_key'],
                                 observations=[{'url': item['source_url'], 'title': 'Arquivo',
                                                'focus_opportunity_id': focus,
                                                'linked_document_batch': {'next_offset': 8},
                                                'discovery_cursor': {'pending': ['https://example.org/banca'], 'visited': [],
                                                                     'inventory': [], 'banks': []}}])
            self.repo.record_source_run('history', result, expected_checkpoint=self.repo.source_checkpoint('history'))
        restarted = LocalRepository(self.repo.path)
        calls = []

        def history_collector(focus, **state):
            calls.append(focus['id'])
            self.assertEqual(state['linked_document_offsets'][focus['source_url']], 8)
            self.assertIn(focus['source_url'], state['discovery_cursors'])
            self.assertEqual(set(state['discovery_cursors']), {focus['source_url']})
            self.assertEqual(focus['research_context']['role_terms'], ['Analista de Tecnologia da Informação'])
            self.assertEqual(state['as_of'].isoformat(), '2026-10-31')
            return self.result('history', focus_opportunity_id=focus['id'], sweep_complete=True,
                               observations=[{'url': focus['source_url'], 'title': 'Arquivo',
                                              'focus_opportunity_id': focus['id'],
                                              'linked_document_batch': {'next_offset': 0}, 'discovery_cursor': None}])

        results = run_history_due(restarted, self.snapshot, history_collector,
                                  datetime(2026, 11, 1, 0, 1, tzinfo=timezone.utc))
        self.assertEqual(set(calls), {'first', 'second'})
        self.assertEqual(len(results), 2)
        self.assertEqual(restarted.discovery_cursors('history'), {})
        self.assertTrue(all(offset == 0 for offset in restarted.linked_document_offsets('history').values()))
        calls.clear()
        run_history_due(restarted, self.snapshot, history_collector,
                         datetime(2026, 11, 1, 0, 2, tzinfo=timezone.utc))
        self.assertEqual(calls, [])

    def test_historical_collection_pauses_without_subscribers_and_resumes_only_requested_work(self):
        subscriber = self.history_subscriber()
        self.history_contest('focus')
        self.repo.record_source_run('history', self.result('history', focus_opportunity_id='focus',
            sweep_complete=False, requested_as_of='2026-10-31'))
        checkpoint = self.repo.source_checkpoint('history')
        calls = []
        def collector(focus, **state):
            calls.append(focus['id'])
            return self.result('history', focus_opportunity_id=focus['id'], sweep_complete=False)
        now = datetime(2026, 11, 1, tzinfo=timezone.utc)
        self.assertEqual(run_history_due(self.repo, self.snapshot, collector, now), [])
        self.assertEqual(self.repo.source_checkpoint('history'), checkpoint)
        self.repo.save(subscriber, 'focus')
        self.assertTrue(self.repo.has_subscribers('focus'))
        run_history_due(self.repo, self.snapshot, collector, now)
        self.assertEqual(calls, ['focus'])
        self.repo.unsave(subscriber, 'focus')
        self.assertFalse(self.repo.has_subscribers('focus'))
        run_history_due(self.repo, self.snapshot, collector, now)
        self.assertEqual(calls, ['focus'])

    def test_pending_linked_work_prevents_false_completion_at_the_end_of_a_listing(self):
        for source in self.source_ids:
            observations = [{'url': 'https://example.org/parent', 'title': 'Edital',
                             'linked_document_batch': {'next_offset': 8}}] if source == self.primary else []
            self.repo.record_source_run(source, self.result(source, sweep_complete=True, observations=observations),
                                        expected_checkpoint=self.repo.source_checkpoint(source))
        latest = next(item for item in self.repo.source_status() if item['source_id'] == self.primary)
        self.assertFalse(latest['last_attempt']['sweep_complete'])
        calls = []
        def collector(source, **arguments):
            calls.append(source)
            return self.result(source, sweep_complete=True, observations=[
                {'url': 'https://example.org/parent', 'title': 'Edital', 'linked_document_batch': {'next_offset': 0}}])
        run_due(self.repo, self.snapshot, collector, datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(calls, [self.primary])
        self.assertTrue(next(item for item in self.repo.source_status() if item['source_id'] == self.primary)['last_attempt']['sweep_complete'])

    def test_parent_removed_from_listing_resumes_from_original_metadata_after_restart(self):
        parent = {'url': 'https://www.in.gov.br/web/dou/-/original', 'title': 'Original contest title',
                  'institution': 'Ministério da Gestão', 'excerpt': 'Old search snippet',
                  'documents': [{'url': 'https://www.in.gov.br/old.pdf', 'sha256': 'old',
                                 'pages': [{'page': 1, 'text': 'Old body must not be recrawled as fresh evidence'}]}],
                  'document_errors': [{'url': 'https://www.in.gov.br/error.pdf', 'error': 'HTTP 503'}],
                  'document_inventory': [{'url': 'https://www.in.gov.br/error.pdf', 'kind': 'edital',
                                          'label': 'Edital original', 'discovered_from': 'https://www.in.gov.br/web/dou/-/original'}],
                  'linked_document_batch': {'next_offset': 8},
                  'discovery_cursor': {'pending': ['https://www.in.gov.br/child'], 'visited': [],
                                       'inventory': [], 'banks': []}}
        for source in self.source_ids:
            result = self.result(source, sweep_complete=True, observations=[parent] if source == self.primary else [])
            self.repo.record_source_run(source, result, expected_checkpoint=self.repo.source_checkpoint(source))
        restarted = LocalRepository(self.repo.path)
        calls = []
        def collector(source, **state):
            calls.append(source)
            self.assertEqual(len(state['pending_observations']), 1)
            retained = state['pending_observations'][0]
            self.assertEqual(retained['title'], parent['title'])
            self.assertEqual(retained['institution'], parent['institution'])
            self.assertEqual(retained['excerpt'], '')
            self.assertFalse({'documents', 'assessment', 'document_errors', 'discovery_cursor'} & set(retained))
            self.assertEqual(retained['document_inventory'], parent['document_inventory'])
            self.assertIn(parent['url'], state['discovery_cursors'])
            return self.result(source, sweep_complete=True, observations=[
                {**retained, 'retained_pending': True, 'linked_document_batch': {'next_offset': 0}, 'discovery_cursor': None,
                 'documents': [{'url': 'https://www.in.gov.br/error.pdf', 'sha256': 'recovered', 'status': 'extracted'}]}])
        run_due(restarted, self.snapshot, collector, datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(calls, [self.primary])
        self.assertEqual(restarted.pending_observations(self.primary), [])
        self.assertEqual(restarted.discovery_cursors(self.primary), {})

    def test_future_orphan_backoff_does_not_trigger_a_one_minute_retry_loop(self):
        parent = 'https://www.in.gov.br/web/dou/-/old'
        for source in self.source_ids:
            result = self.result(source, sweep_complete=True)
            if source == self.primary:
                result.update(sweep_complete=False, retained_pending_batch={
                    'all_deferred': True, 'normal_sweep_complete': True, 'deferred_parent_urls': [parent],
                    'next_retry_at': '2026-10-31T12:15:00+00:00'})
                result['observations'] = [{'url': parent, 'title': 'Old contest',
                    'linked_document_batch': {'next_offset': 8},
                    'document_errors': [{'url': 'https://www.in.gov.br/edital.pdf', 'error': 'HTTP 503'}]}]
            self.repo.record_source_run(source, result, expected_checkpoint=self.repo.source_checkpoint(source))
        calls = []
        def collector(source, **state):
            calls.append(source)
            return self.result(source)
        run_due(self.repo, self.snapshot, collector, datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(calls, [])
        run_due(self.repo, self.snapshot, collector, datetime(2026, 10, 31, 12, 15, tzinfo=timezone.utc))
        self.assertEqual(calls, [self.primary])

    def test_legacy_partial_listing_without_progress_metadata_is_resumed(self):
        legacy = {'source': 'legacy-fixture', 'status': 'partial', 'checked_at': '2026-10-31T12:00:00Z', 'observations': []}
        self.assertEqual(next_check_at(legacy), datetime(2026, 10, 31, 12, 1, tzinfo=timezone.utc))

    def test_backfill_partitions_five_years_without_gaps_or_overlapping_daily_window(self):
        state = initial_backfill(self.primary, date(2026, 10, 31))
        self.assertEqual(state['from_date'], '2021-10-31')
        self.assertEqual(state['to_date'], '2026-10-23')
        windows = []
        def collector(source, **arguments):
            cursor = arguments['search_cursor']
            windows.append((date.fromisoformat(cursor['start_date']), date.fromisoformat(cursor['end_date'])))
            self.assertLessEqual((windows[-1][1] - windows[-1][0]).days, 6)
            self.assertEqual(arguments['document_limit'], 0)
            self.assertTrue(arguments['inventory_only'])
            self.assertEqual(arguments['page_limit'], 2)
            return self.result(source, sweep_complete=True, search_batch={'listing_complete': True, 'next_cursor': None})
        while not self.repo.backfill_progress().get(self.primary, {}).get('complete'):
            run_backfill_once(self.repo, self.primary, collector, date(2026, 10, 31))
        progress = self.repo.backfill_progress()[self.primary]
        self.assertEqual(len(windows), progress['windows_total'])
        self.assertEqual(windows[-1][0], date(2021, 10, 31))
        for newer, older in zip(windows, windows[1:]):
            self.assertEqual(older[1] + timedelta(days=1), newer[0])
        self.assertEqual(self.repo.source_checkpoint(self.primary)['generation'], 0)
        self.assertEqual(self.repo.source_status(), [])

    def test_historical_inventory_survives_restart_and_processes_non_it_documents(self):
        from app.collection import collect_configured
        definition = self.repo.get_collection_sources(self.reader)[0]
        self.repo.set_collection_sources(self.reader, [{**definition, 'config': {'include_root': False}}])
        source = configured_targets(self.repo, self.reader)[0]['id']
        listing = b'<a href="/edital-contador-2024">Concurso Contador 2024</a><a href="/edital-tae-2024">Concurso TAE 2024</a>'
        with patch('collectors.sources.fetch', return_value=listing), patch('collectors.documents.fetch') as downloads:
            run_backfill_once(self.repo, source, collect_configured, date(2026, 10, 31))
        downloads.assert_not_called()
        restarted = LocalRepository(self.repo.path)
        self.assertEqual(restarted.backfill_progress()[source]['windows_completed'], 1)
        self.assertEqual(len(restarted.pending_observations(source)), 2)
        with patch('collectors.sources.fetch', return_value=b''), \
                patch('collectors.documents.fetch', return_value=b'<article>Concurso publico. Cargo: Contador. Vagas: 2.</article>'):
            result = _run_source(restarted, source, collect_configured)
        self.assertTrue(any(item.get('documents') for item in result['observations']))
        self.assertEqual(len(restarted.pending_observations(source)), 1)

    def test_legacy_completed_windows_are_reenumerated_without_deleting_evidence(self):
        legacy = {**initial_backfill(self.primary, date(2026, 10, 31)), 'version': 1, 'complete': True}
        with self.repo.connection() as db:
            import json
            db.execute('INSERT INTO source_offsets(source_id,next_offset,generation,search_cursor) VALUES(?,0,0,?)',
                       ('backfill:' + self.primary, json.dumps(legacy)))
        def collector(source, **arguments):
            self.assertTrue(arguments['inventory_only'])
            return self.result(source, sweep_complete=True, search_batch={'listing_complete': True, 'next_cursor': None})
        run_backfill_once(self.repo, self.primary, collector, date(2026, 11, 1))
        current = self.repo.backfill_progress()[self.primary]
        self.assertEqual(current['version'], 2)
        self.assertEqual(current['windows_completed'], 1)
        self.assertFalse(current['complete'])

    def test_expanded_window_preserves_current_historical_cursor_and_completed_windows(self):
        state = {**initial_backfill(self.primary, date(2026, 10, 31)), 'from_date': '2022-10-31',
                 'windows_completed': 7, 'windows_total': 208}
        state['collector_cursor']['page'] = 4
        with self.repo.connection() as db:
            db.execute('INSERT INTO source_offsets(source_id,next_offset,generation,search_cursor) VALUES(?,0,0,?)',
                       ('backfill:' + self.primary, json.dumps(state)))
        def collector(source, **arguments):
            self.assertEqual(arguments['search_cursor']['page'], 4)
            return self.result(source, status='failed')
        run_backfill_once(self.repo, self.primary, collector, date(2026, 10, 31))
        current = self.repo.backfill_progress()[self.primary]
        self.assertEqual(current['from_date'], '2021-10-31')
        self.assertEqual(current['windows_completed'], 7)
        self.assertEqual(current['collector_cursor']['page'], 4)
        self.assertGreater(current['windows_total'], state['windows_total'])

    def test_completed_shorter_history_resumes_only_the_added_older_range(self):
        state = {**initial_backfill(self.primary, date(2026, 10, 31)), 'from_date': '2022-10-31',
                 'complete': True, 'windows_completed': 208, 'windows_total': 208}
        self.assertTrue(_backfill_due(state, datetime(2026, 10, 31, tzinfo=timezone.utc)))
        with self.repo.connection() as db:
            db.execute('INSERT INTO source_offsets(source_id,next_offset,generation,search_cursor) VALUES(?,0,0,?)',
                       ('backfill:' + self.primary, json.dumps(state)))
        def collector(source, **arguments):
            self.assertEqual(arguments['search_cursor']['end_date'], '2022-10-30')
            return self.result(source, sweep_complete=True, search_batch={'listing_complete': True, 'next_cursor': None})
        run_backfill_once(self.repo, self.primary, collector, date(2026, 10, 31))
        current = self.repo.backfill_progress()[self.primary]
        self.assertEqual(current['windows_completed'], 209)
        self.assertEqual(current['from_date'], '2021-10-31')
        self.assertFalse(current['complete'])

    def test_backfill_restart_keeps_window_and_document_offset_and_failure_does_not_advance(self):
        calls = []
        def collector(source, **arguments):
            calls.append(arguments)
            return self.result(source, sweep_complete=False, document_batch={'next_offset': 10},
                               search_batch={'listing_complete': True, 'next_cursor': arguments['search_cursor']})
        run_backfill_once(self.repo, self.state_source, collector, date(2026, 10, 31))
        restarted = LocalRepository(self.repo.path)
        initial_state = restarted.backfill_progress()[self.state_source]
        def failing(source, **arguments):
            calls.append(arguments)
            return self.result(source, status='failed')
        run_backfill_once(restarted, self.state_source, failing, date(2026, 11, 1))
        self.assertEqual(calls[1]['document_offset'], 10)
        self.assertEqual(calls[1]['search_cursor'], calls[0]['search_cursor'])
        state = restarted.backfill_progress()[self.state_source]
        self.assertEqual(state['anchor_date'], '2026-10-31')
        self.assertEqual(state['windows_completed'], 0)
        self.assertEqual(state['collector_cursor'], initial_state['collector_cursor'])
        self.assertEqual(restarted.source_checkpoint('backfill:' + self.state_source)['offset'], 10)

    # Deployment profiles queue publication while independent source writes continue.
    @patch.dict('os.environ',{'DENTRO_INCREMENTAL_CATALOG':'1'})
    def test_slow_source_does_not_block_other_worker_slots(self):
        released, started = Event(), Event()
        calls = []
        def collector(source, **arguments):
            calls.append(source)
            if source == self.primary:
                started.set()
                self.assertTrue(released.wait(5))
            return self.result(source, sweep_complete=True)
        worker = CollectionWorker(self.repo, self.snapshot, collector, workers=2)
        self.addCleanup(worker.close)
        self.addCleanup(released.set)
        now = datetime(2026, 10, 31, 12, tzinfo=timezone.utc)
        worker.tick(now)
        deadline = time.monotonic() + 3
        while not started.is_set() and time.monotonic() < deadline:
            worker.tick(now)
            time.sleep(.01)
        self.assertTrue(started.wait(1))
        deadline = time.monotonic() + 3
        while self.secondary not in calls and time.monotonic() < deadline:
            worker.tick(now)
            time.sleep(.01)
        self.assertIn(self.secondary, calls)
        self.assertIn(self.primary, worker.running)
        released.set()

    @patch.dict('os.environ',{'DENTRO_INCREMENTAL_CATALOG':'1'})
    def test_collection_harvest_queues_publication_independently(self):
        from concurrent.futures import Future
        self.history_contest('pending-projection')
        result=_run_source(self.repo,self.primary,lambda source,**_:self.result(source,sweep_complete=True))
        completed=Future();completed.set_result(result)
        worker=CollectionWorker(self.repo,self.snapshot,workers=1)
        self.addCleanup(worker.close)
        worker.running[self.primary]=completed
        self.assertEqual(worker._harvest(),[result])
        with self.repo.connection() as db:
            jobs=[dict(row) for row in db.execute("SELECT kind,state FROM worker_jobs WHERE kind IN ('catalog_project','catalog_publish')")]
        self.assertEqual(jobs.count({'kind':'catalog_project','state':'queued'}),1)
        self.assertNotIn({'kind':'catalog_publish','state':'queued'},jobs)
        from app.catalog_projection import project_catalog
        from app.job_queue import JobQueue
        queue=JobQueue(self.repo);projection=queue.claim(['catalog_project'])
        project_catalog(self.repo,projection);queue.finish(projection)
        prepared=Future();prepared.set_result(result);worker.running[self.primary]=prepared
        self.assertEqual(worker._harvest(),[result])
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='catalog_publish' AND state='queued'").fetchone()[0],1)
        self.assertFalse(Path(self.snapshot).exists())


if __name__ == '__main__':
    unittest.main()
