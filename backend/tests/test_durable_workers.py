from postgres_fixtures import PostgreSQLFixture as LocalRepository
import tempfile
import time
import unittest
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs

from app.collection import configured_targets
from app.coverage_worker import check_source
from app.dispatcher import dispatch
from app.job_queue import JobQueue
from app.source_registry import SourceRegistry
from app.worker import process_job
from platform_fixtures import seed_registry, configure_owner


class DurableWorkerTest(unittest.TestCase):
    def test_download_stages_each_get_a_turn_despite_old_attachment_backlog(self):
        from app.worker import claim_download
        self.queue.enqueue('document_link_attach', 'old-attachment', {}, available_at=1)
        self.queue.enqueue('document_links_scan', 'scan', {})
        self.queue.enqueue('document_links', 'fetch', {})
        claimed = []
        for turn in range(3):
            job = claim_download(self.queue, turn)
            claimed.append(job['kind'])
            self.queue.finish(job)
        self.assertEqual(claimed, ['document_links', 'document_link_attach', 'document_links_scan'])

    def test_download_pressure_does_not_claim_or_defer_fetches_repeatedly(self):
        from app.worker import claim_download
        with self.repo.connection() as db:
            db.execute('''INSERT INTO extraction_documents(archive_key,job_key,document,status,updated_at)
                VALUES ('pending','pending','{}','pending',0)''')
        self.queue.enqueue('document_links', 'fetch', {})
        self.queue.enqueue('document_link_attach', 'attach', {})
        with patch.dict('os.environ', {'DENTRO_PROGRESSIVE_EXTRACTION': '1', 'DENTRO_MAX_PENDING_DOCUMENTS': '1',
                                      'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            self.assertEqual(claim_download(self.queue, 0)['kind'], 'document_link_attach')
        self.assertEqual(self.queue.get('fetch')['attempts'], 0)
        self.assertEqual(self.queue.get('fetch')['state'], 'queued')

    def test_removed_publication_permission_cancels_instead_of_retrying(self):
        source = configured_targets(self.repo, self.owner)[0]
        url = 'https://publisher.example.org/concurso/1'
        document = {'url': url, 'media_type': 'text/html', 'status': 'extracted',
                    'sha256': 'a' * 64,
                    'pages': [{'page': None, 'text': 'Official publication without follow-up links.'}]}
        run = self.repo.record_source_run(source['id'], {**self.result(source['id']), 'observations': [
            {'url': url, 'title': 'Concurso', 'source_definition': source, 'documents': [document]}]})
        origin = self.repo.source_observations(run)[0]
        self.queue.enqueue('document_links', 'rejected-link', {'source_id': source['id'],
            'observation_id': origin['id'], 'discovered_from': url, 'url': 'https://publisher.example.org/unobserved.pdf'})
        job = self.queue.claim(['document_links'])
        with patch('collectors.documents.fetch', side_effect=AssertionError('Unexpected download')):
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'cancelled')
        stored = self.queue.get('rejected-link')
        self.assertEqual(stored['state'], 'cancelled')
        self.assertEqual(stored['last_error'], 'Deferred document has no authorized publication chain')

    def test_legacy_navigation_download_is_cancelled_before_network_access(self):
        source = configured_targets(self.repo, self.owner)[0]
        url = 'https://publisher.example.org/concurso/1'
        child = 'https://publisher.example.org/concursos-gerais'
        Path(self.directory.name, 'legacy-html').write_text(
            '<nav><a href="/concursos-gerais">Concursos públicos</a></nav><main>Concurso atual</main>')
        document = {'url': url, 'media_type': 'text/html', 'status': 'extracted',
                    'archive_key': 'legacy-html', 'sha256': 'a' * 64,
                    'pages': [{'page': None, 'text': 'Concurso atual'}],
                    'related_pages': [{'url': child, 'label': 'Concursos públicos'}]}
        run = self.repo.record_source_run(source['id'], {**self.result(source['id']), 'observations': [
            {'url': url, 'title': 'Concurso', 'source_definition': source, 'documents': [document]}]})
        origin = self.repo.source_observations(run)[0]
        self.queue.enqueue('document_links', 'legacy-navigation', {'source_id': source['id'],
            'observation_id': origin['id'], 'discovered_from': url, 'url': child})
        job = self.queue.claim(['document_links'])
        with patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name}), \
                patch('collectors.documents.fetch', side_effect=AssertionError('Unexpected download')):
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'cancelled')
        self.assertEqual(self.queue.get('legacy-navigation')['last_error'],
                         'Deferred link belongs only to global site navigation')

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = LocalRepository(str(Path(self.directory.name) / 'workers.sqlite'))
        self.entry = seed_registry(self.repo, self.directory.name)
        self.owner = configure_owner(self.repo, self.entry['definition'])
        self.queue = JobQueue(self.repo)
        self.snapshot = str(Path(self.directory.name) / 'catalog.json')

    def result(self, source, **options):
        return {'source': source, 'status': 'partial', 'checked_at': datetime.now(timezone.utc).isoformat(),
                'sweep_complete': True, 'observations': [], 'document_batch': {'next_offset': 0}}

    def collection_job(self):
        source = configured_targets(self.repo, self.owner)[0]['id']
        self.queue.enqueue('collection', 'collection:' + source, {'source_id': source, 'mode': 'daily'})
        return self.queue.claim(['collection'])

    def test_full_pdf_queue_does_not_stop_metadata_collection(self):
        with self.repo.connection() as db:
            db.execute('''INSERT INTO extraction_documents(archive_key,job_key,document,status,updated_at)
                VALUES ('pending','pending','{}','pending',0)''')
        seen = []
        def listing(source, **options):
            seen.append(options)
            return {**self.result(source), 'metadata_only': True,
                    'search_batch': {'listing_complete': True, 'next_cursor': None}}
        with patch.dict('os.environ', {'DENTRO_PROGRESSIVE_EXTRACTION': '1',
                'DENTRO_MAX_PENDING_DOCUMENTS': '1', 'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            job = self.collection_job()
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot, listing), 'succeeded')
        self.assertTrue(seen[0]['inventory_only'])
        self.assertEqual(seen[0]['document_limit'], 0)
        self.assertEqual(seen[0]['pending_observations'], [])

    def test_metadata_root_enters_authorized_shared_download_queue(self):
        from app.document_links import collect_document_link, attach_document_link
        source = configured_targets(self.repo, self.owner)[0]
        url = 'https://publisher.example.org/concurso/1'
        observation = {'url': url, 'title': 'Concurso público 01/2026', 'source_definition': source,
                       'discovery_cursor': {'pending': [url]},
                       'admission': {'action': 'inspect', 'reason': 'metadata_incomplete'}}
        with patch.dict('os.environ', {'DENTRO_PROGRESSIVE_EXTRACTION': '1',
                'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            self.repo.record_source_run(source['id'], {**self.result(source['id']), 'metadata_only': True,
                                                       'observations': [observation]},
                                        expected_checkpoint=self.repo.source_checkpoint(source['id']))
            self.assertTrue(self.repo.discovery_cursors(source['id']))
            job = self.queue.claim(['document_links'])
            self.assertEqual(job['payload']['url'], url)
            rejected = {**job, 'payload': {**job['payload'], 'url': 'https://youtube.com/unrelated'}}
            with self.assertRaises(ValueError):
                collect_document_link(self.repo, rejected)
            with patch('collectors.documents.fetch', return_value=b'<html><body>Concurso publico edital com informacoes oficiais.</body></html>'):
                self.assertEqual(collect_document_link(self.repo, job)['downloaded'], 1)
            self.queue.finish(job)
            attachment = self.queue.claim(['document_link_attach'])
            self.assertIsNotNone(attachment)
            result = attach_document_link(self.repo, attachment)
            stored = self.repo.source_observations(result['run_id'])[0]
            self.assertIsNone(stored['discovery_cursor'])
            self.assertEqual(self.repo.discovery_cursors(source['id']), {})
            self.assertIsNotNone(self.queue.claim(['document_links_scan']))
            self.queue.finish(attachment)
            from datetime import timedelta
            refreshed = {**self.result(source['id']), 'metadata_only': True, 'observations': [observation],
                         'checked_at': (datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat()}
            self.repo.record_source_run(source['id'], refreshed)
            self.assertIsNotNone(self.queue.claim(['document_links']))

    def test_producer_and_consumer_share_only_persistent_job_state(self):
        self.assertEqual(len(dispatch(self.repo)), 4)
        self.assertEqual(dispatch(self.repo), [])
        job = JobQueue(LocalRepository(self.repo.path)).claim(['collection'])
        self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot, self.result), 'succeeded')
        self.assertEqual(self.repo.source_runs()[0]['source_id'], job['payload']['source_id'])
        self.assertTrue(Path(self.snapshot).exists())
        self.assertEqual(dispatch(self.repo), [])

    def test_inspected_closed_root_does_not_expand_into_pdf_downloads(self):
        from app.document_links import collect_document_link, attach_document_link, scan_document_links
        self.repo.set_collection_sources(self.owner, [{**self.entry['definition'], 'role': 'institution'}])
        source = configured_targets(self.repo, self.owner)[0]
        url = 'https://publisher.example.org/concurso/1'
        observation = {'url': url, 'title': 'Concurso 01/2025', 'source_definition': source,
                       'discovery_cursor': {'pending': [url]}}
        body = b'<h1>Concurso Edital 01/2025</h1><p>Inscricoes de 01/01/2025 a 31/01/2025.</p><a href="/edital.pdf">Edital de abertura</a>'
        with patch.dict('os.environ', {'DENTRO_PROGRESSIVE_EXTRACTION': '1',
                'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            self.repo.record_source_run(source['id'], {**self.result(source['id']), 'metadata_only': True,
                                                       'observations': [observation]})
            job = self.queue.claim(['document_links'])
            with patch('collectors.documents.fetch', return_value=body):
                collect_document_link(self.repo, job)
            self.queue.finish(job)
            attach = self.queue.claim(['document_link_attach'])
            result = attach_document_link(self.repo, attach)
            stored = self.repo.source_observations(result['run_id'])[0]
            self.assertEqual(stored['admission']['action'], 'exclude')
            scan = self.queue.claim(['document_links_scan'])
            self.assertEqual(scan_document_links(self.repo, scan)['queued_document_links'], 0)
            self.assertIsNone(self.queue.claim(['document_links']))

    def test_removed_account_source_cancels_queued_work_before_any_network_access(self):
        job = self.collection_job()
        self.repo.set_collection_sources(self.owner, [])
        with patch('app.worker.collect_configured', side_effect=AssertionError('Unexpected network call')):
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot,
                lambda *args, **kwargs: self.fail('Unexpected collection')), 'cancelled')
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'cancelled')
        self.assertEqual(self.repo.source_runs(), [])

    def test_historical_enumeration_is_not_deprioritized_behind_daily_work(self):
        definition = self.entry['definition']
        self.repo.set_collection_sources(self.owner, [{**definition, 'config': {**definition['config'], 'backfill': True}}])
        dispatch(self.repo)
        daily = self.queue.claim(['collection'])
        self.assertEqual(daily['payload']['mode'], 'daily')
        self.queue.finish(daily)
        dispatch(self.repo)
        historical = self.queue.claim(['collection'])
        self.assertEqual(historical['payload']['mode'], 'backfill')
        self.assertEqual(historical['priority'], daily['priority'])

    def test_worker_exceptions_are_retried_without_discarding_the_job(self):
        job = self.collection_job()
        def failure(*args, **kwargs):
            raise URLError('Publisher is unavailable')
        self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot, failure), 'retry')
        current = self.queue.get(job['job_key'])
        self.assertEqual(current['state'], 'queued')
        self.assertEqual(current['last_error'], 'URLError: <urlopen error Publisher is unavailable>')

    def test_gpu_contention_defers_without_consuming_failure_attempts(self):
        from app.layout_engine import _admission
        from runtime.gpu_lock import gpu_lease
        job = self.collection_job()
        def busy(*args, **kwargs):
            with _admission('cuda:0'):
                self.fail('Unexpected GPU admission')
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ',
                {'DENTRO_LAYOUT_PHYSICAL_GPU': '0', 'DENTRO_GPU_LOCK_DIR': folder,
                 'DENTRO_GPU_WAIT_SECONDS': '1', 'DENTRO_LAYOUT_BUSY_POLICY': 'defer'}):
            with gpu_lease(folder):
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot, busy), 'deferred')
        current = self.queue.get(job['job_key'])
        self.assertEqual(current['state'], 'queued')
        self.assertEqual(current['attempts'], 0)
        self.assertEqual(current['last_error'], 'GPU admission unavailable')

    def test_exhausted_collection_is_automatically_retried_after_cooldown(self):
        job = self.collection_job()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',updated_at=? WHERE id=?",
                       (int(time.time()) - 3601, job['id']))
        dispatch(self.repo)
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'queued')

    def test_failed_collection_schedules_verified_url_repair(self):
        self.repo.set_collection_sources(self.owner, [{**self.entry['definition'], 'registry_id': self.entry['id']}])
        job = self.collection_job()
        source = job['payload']['source_id']
        self.repo.record_source_run(source, {**self.result(source), 'status': 'failed'},
                                    expected_checkpoint=self.repo.source_checkpoint(source))
        self.queue.finish(job, 'Collection failed')
        dispatch(self.repo)
        self.assertEqual(self.queue.get('source_repair:' + self.entry['id'])['state'], 'queued')

    def test_heartbeat_keeps_long_io_owned_while_other_workers_poll(self):
        self.collection_job()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='queued',lease_token=NULL,lease_until=NULL,attempts=0")
        job = self.queue.claim(['collection'], lease_seconds=2)
        entered, release = Event(), Event()
        def slow(source, **options):
            entered.set()
            release.wait(8)
            return self.result(source)
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(process_job, self.repo, self.queue, job, self.snapshot, slow, 2)
            self.assertTrue(entered.wait(2))
            try:
                time.sleep(2.2)
                self.assertIsNone(self.queue.claim(['collection']))
            finally:
                release.set()
            self.assertEqual(running.result(timeout=5), 'succeeded')

    def test_coverage_verification_archives_evidence_and_does_not_approve_discovered_channels(self):
        self.queue.enqueue('coverage', 'coverage', {'source_id': self.entry['id']})
        job = self.queue.claim(['coverage'])
        html = b'<a href="https://publisher.example.org/diary">Diario Oficial</a>'
        with patch('app.coverage_worker.fetch', return_value=html), patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            result = check_source(self.repo, self.entry['id'], job)
        self.assertEqual(result['status'], 'reachable')
        self.assertEqual(result['discovered'], 1)
        entry = SourceRegistry(self.repo).get(self.entry['id'])
        self.assertEqual(entry['collection_status'], 'unvalidated')
        self.assertGreater(entry['next_check_at'], int(time.time()))
        self.assertTrue((Path(self.directory.name) / entry['endpoint_verification']['archive_key']).exists())
        with self.repo.connection() as db:
            import json
            candidate = json.loads(db.execute('SELECT payload FROM registry_sources WHERE id<>?', (entry['id'],)).fetchone()[0])
        self.assertIsNone(candidate['definition'])
        self.assertEqual(candidate['authority_status'], 'pending')
        self.assertTrue(candidate['discovery_evidence']['official_link']['archive_key'])

    def test_coverage_network_failure_is_persisted_and_scheduled_for_recheck(self):
        self.queue.enqueue('coverage', 'coverage', {})
        job = self.queue.claim(['coverage'])
        with patch('app.coverage_worker.fetch', side_effect=URLError('Offline')):
            result = check_source(self.repo, self.entry['id'], job)
        self.assertEqual(result['status'], 'unavailable')
        current = SourceRegistry(self.repo).get(self.entry['id'])
        self.assertEqual(current['endpoint_verification']['error'], 'URLError')
        self.assertGreater(current['next_check_at'], int(time.time()))

    def test_coverage_uses_configured_json_request_and_does_not_claim_coverage(self):
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.entry['id'])
        entry['definition'] = {**entry['definition'], 'adapter': 'json', 'config': {
            'request': {'query': {'date': '{publication_date}', 'token': 'fixture-secret'}}, 'date_partition': 'day',
            'items_path': 'items', 'fields': {'title': 'title', 'url': 'url'}}}
        registry.revise(entry, entry['revision'], 'fixture')
        self.queue.enqueue('coverage', 'configured-health', {})
        job = self.queue.claim(['coverage'])
        def response(url, **kwargs):
            if '?date=' not in url:
                raise HTTPError(url, 400, 'missing date', {}, None)
            self.assertIsNotNone(kwargs.get('cookie_jar'))
            return b'{"items": []}'
        with patch('app.coverage_worker.fetch', side_effect=response), patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            result = check_source(self.repo, entry['id'], job)
        self.assertEqual(result['status'], 'reachable')
        current = registry.get(entry['id'])
        self.assertFalse(current['endpoint_verification']['historical_coverage_verified'])
        self.assertNotIn('fixture-secret', str(current['endpoint_verification']))
        self.assertEqual(current['collection_status'], 'unvalidated')

    def test_coverage_json_error_page_is_not_reachable(self):
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.entry['id'])
        entry['definition'] = {**entry['definition'], 'adapter': 'json', 'config': {
            'items_path': 'items', 'fields': {'title': 'title', 'url': 'url'}}}
        registry.revise(entry, entry['revision'], 'fixture')
        self.queue.enqueue('coverage', 'json-error', {})
        with patch('app.coverage_worker.fetch', return_value=b'<html><title>Error</title></html>'):
            result = check_source(self.repo, entry['id'], self.queue.claim(['coverage']))
        self.assertEqual(result['status'], 'unavailable')

    def test_coverage_http_failures_remain_explicit_and_do_not_expose_urls(self):
        registry = SourceRegistry(self.repo)
        for code in (401, 403):
            self.queue.enqueue('coverage', 'http-' + str(code), {})
            error = HTTPError('https://publisher.example.org/?token=secret', code, 'secret', {}, None)
            with patch('app.coverage_worker.fetch', side_effect=error):
                check_source(self.repo, self.entry['id'], self.queue.claim(['coverage']))
            receipt = registry.get(self.entry['id'])['endpoint_verification']
            self.assertEqual(receipt['http_status'], code)
            self.assertEqual(receipt['transport_status'], 'failed')
            self.assertNotIn('secret', str(receipt))

    def test_coverage_without_recipe_is_unconfigured_without_fetch(self):
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.entry['id'])
        entry['definition'] = None
        registry.revise(entry, entry['revision'], 'fixture')
        self.queue.enqueue('coverage', 'unconfigured', {})
        with patch('app.coverage_worker.fetch', side_effect=AssertionError('unexpected request')):
            result = check_source(self.repo, entry['id'], self.queue.claim(['coverage']))
        self.assertEqual(result['status'], 'unconfigured')
        self.assertEqual(registry.get(entry['id'])['endpoint_verification']['transport_status'], 'not_checked')

    def test_coverage_rejects_http_200_error_title(self):
        self.queue.enqueue('coverage', 'error-title', {})
        with patch('app.coverage_worker.fetch', return_value=b'<html><title> 503 Service Unavailable </title></html>'):
            result = check_source(self.repo, self.entry['id'], self.queue.claim(['coverage']))
        self.assertEqual(result['status'], 'unavailable')
        receipt = SourceRegistry(self.repo).get(self.entry['id'])['endpoint_verification']
        self.assertEqual(receipt['transport_status'], 'reachable')
        self.assertFalse(receipt['historical_coverage_verified'])

    def test_coverage_timeout_remains_a_failure(self):
        self.queue.enqueue('coverage', 'timeout', {})
        with patch('app.coverage_worker.fetch', side_effect=TimeoutError('timeout')):
            result = check_source(self.repo, self.entry['id'], self.queue.claim(['coverage']))
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(SourceRegistry(self.repo).get(self.entry['id'])['endpoint_verification']['error'], 'TimeoutError')

    def test_coverage_does_not_write_over_new_source_revision(self):
        registry = SourceRegistry(self.repo)
        self.queue.enqueue('coverage', 'revision', {})
        def response(url, **kwargs):
            changed = registry.get(self.entry['id'])
            changed['label'] = 'Revised publisher'
            registry.revise(changed, changed['revision'], 'fixture_update')
            return b'<html><title>Official journal</title></html>'
        with patch('app.coverage_worker.fetch', side_effect=response), patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            with self.assertRaisesRegex(ValueError, 'Registry revision changed'):
                check_source(self.repo, self.entry['id'], self.queue.claim(['coverage']))
        self.assertEqual(registry.get(self.entry['id'])['label'], 'Revised publisher')

    def test_coverage_form_probe_submits_configured_search_without_archiving_secrets(self):
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.entry['id'])
        entry['definition'] = {**entry['definition'], 'adapter': 'form', 'config': {
            'form': {'id': 'search', 'fields': {'from': '{from_date_br}', 'to': '{to_date_br}'},
                     'event_parameter': 'event', 'submit_value': 'find', 'date_column': 0,
                     'title_column': 1, 'date_kind': 'publication'}}}
        registry.revise(entry, entry['revision'], 'fixture')
        self.queue.enqueue('coverage', 'form-health', {})
        requests = []
        def response(url, data=None, **options):
            requests.append((url, data, options))
            values = parse_qs(data.decode()) if data else {}
            start = values.get('from', [''])[0]
            end = values.get('to', [''])[0]
            return (f'<form id="search" action="/journal"><input name="state" value="secret-session">'
                    f'<input name="from" value="{start}"><input name="to" value="{end}">'
                    '<button name="find">Find</button></form>').encode()
        with patch('app.coverage_worker.fetch', side_effect=response), patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            result = check_source(self.repo, entry['id'], self.queue.claim(['coverage']))
        self.assertEqual(result['status'], 'reachable')
        self.assertEqual(len(requests), 2)
        self.assertEqual([item[2]['timeout'] for item in requests], [15, 15])
        self.assertIs(requests[0][2]['cookie_jar'], requests[1][2]['cookie_jar'])
        self.assertIn(b'secret-session', requests[1][1])
        receipt = registry.get(entry['id'])['endpoint_verification']
        self.assertFalse(receipt['historical_coverage_verified'])
        self.assertNotIn('secret-session', str(receipt))
        self.assertNotIn('archive_key', receipt)
        self.assertFalse(any(path.is_file() and b'secret-session' in path.read_bytes()
                             for path in Path(self.directory.name).rglob('*') if path.name != 'workers.sqlite'))

    def test_coverage_spreadsheet_checks_configured_sheet_and_headers(self):
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.entry['id'])
        entry['definition'] = {**entry['definition'], 'adapter': 'spreadsheet', 'config': {
            'sheet': 'Publications', 'fields': {'title': 'Title', 'url': 'URL'}}}
        registry.revise(entry, entry['revision'], 'fixture')
        self.queue.enqueue('coverage', 'spreadsheet-health', {})
        with patch('app.coverage_worker.fetch', return_value=self._health_workbook(['Title', 'URL'])), patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            result = check_source(self.repo, entry['id'], self.queue.claim(['coverage']))
        self.assertEqual(result['status'], 'reachable')
        self.assertFalse(registry.get(entry['id'])['endpoint_verification']['historical_coverage_verified'])
        self.queue.enqueue('coverage', 'spreadsheet-bad', {})
        with patch('app.coverage_worker.fetch', return_value=self._health_workbook(['Wrong'])):
            result = check_source(self.repo, entry['id'], self.queue.claim(['coverage']))
        self.assertEqual(result['status'], 'unavailable')

    @staticmethod
    def _health_workbook(headers):
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            archive.writestr('xl/workbook.xml', '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Publications" r:id="r1"/></sheets></workbook>')
            archive.writestr('xl/_rels/workbook.xml.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
            cells = ''.join(f'<c r="{chr(65 + index)}1" t="inlineStr"><is><t>{header}</t></is></c>' for index, header in enumerate(headers))
            archive.writestr('xl/worksheets/sheet1.xml', '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1">' + cells + '</row></sheetData></worksheet>')
        return output.getvalue()

    def test_coverage_html_error_in_heading_not_only_title(self):
        self.queue.enqueue('coverage', 'error-heading', {})
        with patch('app.coverage_worker.fetch', return_value=b'<html><title>Portal</title><h1>Access denied</h1></html>'):
            result = check_source(self.repo, self.entry['id'], self.queue.claim(['coverage']))
        self.assertEqual(result['status'], 'unavailable')

    def test_coverage_html_errors_and_legitimate_pages(self):
        pages = [
            (b'<html><body>403 Forbidden</body></html>', 'unavailable'),
            (b'Backend temporarily down', 'unavailable'),
            ('<html><title>Portal</title><body>Serviço indisponível</body></html>'.encode(), 'unavailable'),
            (b'<html><title>Portal</title><div class="cf-turnstile"></div></html>', 'unavailable'),
            (b'<html><title>Publications</title><h1>Concurso publico</h1><p>Servico disponivel.</p></html>', 'reachable'),
            (b'<html><title>Portal</title><h1>Erro no edital de concurso</h1><p>Nota de retificacao</p></html>', 'reachable'),
            (b'<html><h1>Publications</h1><p>' + b'Public documents available for search. ' * 4 + b'</p><div class="g-recaptcha"></div></html>', 'reachable'),
        ]
        for index, (body, expected) in enumerate(pages):
            with self.subTest(index=index):
                self.queue.enqueue('coverage', 'error-case-' + str(index), {})
                with patch('app.coverage_worker.fetch', return_value=body), patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
                    result = check_source(self.repo, self.entry['id'], self.queue.claim(['coverage']))
                self.assertEqual(result['status'], expected)

    def test_coverage_form_http_failure_preserves_code_without_secrets(self):
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.entry['id'])
        entry['definition'] = {**entry['definition'], 'adapter': 'form', 'config': {
            'form': {'id': 'search', 'fields': {'from': '{from_date_br}', 'to': '{to_date_br}'},
                     'event_parameter': 'event', 'submit_value': 'find', 'date_column': 0,
                     'title_column': 1, 'date_kind': 'publication'}}}
        registry.revise(entry, entry['revision'], 'fixture')
        self.queue.enqueue('coverage', 'form-forbidden', {})
        error = HTTPError('https://publisher.example.org/?token=secret', 403, 'secret', {}, None)
        with patch('app.coverage_worker.fetch', side_effect=error):
            result = check_source(self.repo, entry['id'], self.queue.claim(['coverage']))
        receipt = registry.get(entry['id'])['endpoint_verification']
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(receipt['http_status'], 403)
        self.assertEqual(receipt['transport_status'], 'failed')
        self.assertNotIn('secret', str(receipt))

    def test_coverage_form_rejects_ignored_search_and_http_200_error(self):
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.entry['id'])
        entry['definition'] = {**entry['definition'], 'adapter': 'form', 'config': {
            'form': {'id': 'search', 'fields': {'from': '{from_date_br}', 'to': '{to_date_br}'},
                     'event_parameter': 'event', 'submit_value': 'find', 'date_column': 0,
                     'title_column': 1, 'date_kind': 'publication'}}}
        registry.revise(entry, entry['revision'], 'fixture')
        form = b'<form id="search" action="/journal"><input name="from"><input name="to"><button name="find">Find</button></form>'
        for index, responses in enumerate(([form, form], [form, b'<h1>Access denied</h1>'])):
            self.queue.enqueue('coverage', 'form-rejected-' + str(index), {})
            with patch('app.coverage_worker.fetch', side_effect=responses):
                result = check_source(self.repo, entry['id'], self.queue.claim(['coverage']))
            receipt = registry.get(entry['id'])['endpoint_verification']
            self.assertEqual(result['status'], 'unavailable')
            self.assertEqual(receipt['transport_status'], 'reachable')
            self.assertFalse(receipt['historical_coverage_verified'])

    def test_coverage_spreadsheet_rejects_error_html_and_corrupt_zip(self):
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.entry['id'])
        entry['definition'] = {**entry['definition'], 'adapter': 'spreadsheet', 'config': {
            'sheet': 'Publications', 'fields': {'title': 'Title', 'url': 'URL'}}}
        registry.revise(entry, entry['revision'], 'fixture')
        for index, body in enumerate((b'<html><h1>Server error</h1></html>', b'PK\x03\x04bad')):
            self.queue.enqueue('coverage', 'bad-workbook-' + str(index), {})
            with patch('app.coverage_worker.fetch', return_value=body):
                result = check_source(self.repo, entry['id'], self.queue.claim(['coverage']))
            self.assertEqual(result['status'], 'unavailable')
            self.assertEqual(registry.get(entry['id'])['endpoint_verification']['transport_status'], 'reachable')
