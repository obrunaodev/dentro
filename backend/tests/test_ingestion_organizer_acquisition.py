import copy
import json
import os
import time
import unittest
from unittest.mock import patch

from app.ingestion_authority import authority_current, qualified_definition
from app.ingestion_organizer_acquisition import dispatch_organizer_acquisitions, request_organizer_acquisition
from app.ingestion_routes import set_route
from app.ingestion_storage import transaction
from app.source_registry import SourceRegistry
from app.worker import process_job
from test_ingestion_organizers import OrganizerAssertions, TARGET
import test_ingestion_contracts as contracts

BODY = b'<html><main><h1>Concurso publico - Edital 01/2026</h1><a href="https://storage.example.org/edital.pdf">Edital de abertura</a></main></html>'


class AcquisitionAssertions:
    prepare = OrganizerAssertions.prepare
    record = OrganizerAssertions.record
    candidate = OrganizerAssertions.candidate
    run_inspection_fetch = OrganizerAssertions.run_inspection_fetch
    inspected = OrganizerAssertions.inspected
    scan = OrganizerAssertions.scan
    retain = OrganizerAssertions.retain
    job = OrganizerAssertions.job
    institution_link = OrganizerAssertions.institution_link

    def acquire(self, body=BODY):
        job = self.queue.claim(['ingestion_organizer_acquire'])
        self.assertIsNotNone(job)
        with patch('app.ingestion_organizer_acquisition.fetch', return_value=body) as fetch:
            outcome = process_job(self.repo, self.queue, job, '/unused/catalog.json')
        if outcome == 'retry':
            self.fail(self.queue.get(job['job_key'])['last_error'])
        with self.repo.connection() as db:
            entry_id = db.execute("SELECT id FROM registry_sources WHERE " + self.repo._json_field(db, 'payload', 'kind') + "='organizer'").fetchone()[0]
        return SourceRegistry(self.repo).get(entry_id), outcome, fetch

    def test_institution_link_acquires_a_finite_reader_without_a_preconfigured_banca(self):
        self.institution_link()
        entry, outcome, fetch = self.acquire()
        self.assertEqual(outcome, 'organizer_reader_ready')
        self.assertTrue(authority_current(self.repo, entry['id']))
        self.assertEqual(entry['reader']['state'], 'enumeration_ready')
        self.assertEqual(entry['protocol_validation']['samples'], [])
        self.assertEqual(entry['protocol_validation']['errors'], [])
        self.assertEqual(entry['discovery_evidence']['method'], 'archived_institution_concurso_link')
        self.assertTrue(entry['discovery_evidence']['official_link']['archive_key'])
        self.assertEqual(len(entry['discovery_evidence']['official_link']['sha256']), 64)
        self.assertEqual(entry['url'], TARGET)
        self.assertEqual(qualified_definition(entry)['path_prefix'], '/concursos/one')
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(fetch.call_args.kwargs['permission'], {'roots': [], 'exact': [TARGET]})
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 0)
            self.assertIsNone(db.execute('SELECT mode FROM ingestion_routes WHERE id=?', ('source:' + entry['id'],)).fetchone())
            self.assertGreater(db.execute('SELECT next_check_at FROM source_validation_tasks WHERE source_id=?', (entry['id'],)).fetchone()[0], 0)

    def test_acquired_reader_reaches_the_same_edition_after_explicit_cohort_activation(self):
        from app.ingestion_listing import request_listing
        self.institution_link()
        entry, outcome, _ = self.acquire()
        self.assertEqual(outcome, 'organizer_reader_ready')
        set_route(self.repo, 'source:' + entry['id'], 'v2', 0, {'reason': 'isolated endpoint acceptance cohort'})
        request_listing(self.repo, entry['id'], {**entry['definition'], 'registry_id': entry['id']})
        with patch('collectors.sources.fetch', return_value=BODY) as listing:
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_listing']), '/unused/catalog.json'), 'idle')
        self.assertEqual(listing.call_count, 1)
        for kind in ('ingestion_admission', 'ingestion_inspection', 'ingestion_inspection_cpu', 'ingestion_admission', 'ingestion_container'):
            job = self.queue.claim([kind])
            self.assertIsNotNone(job, kind)
            self.assertNotIn(process_job(self.repo, self.queue, job, '/unused/catalog.json'), ('retry', 'superseded'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM contest_workspaces WHERE id<>'workspace'").fetchone()[0], 1)
            grants = db.execute('SELECT workspace_id,payload FROM ingestion_resource_grants').fetchall()
        self.assertEqual(len(grants), 1)
        self.assertEqual(grants[0]['workspace_id'], self.parent_workspace['id'])
        self.assertEqual(json.loads(grants[0]['payload'])['url'], 'https://storage.example.org/edital.pdf')

    def test_article_structure_is_supported(self):
        self.institution_link()
        entry, outcome, _ = self.acquire(BODY.replace(b'main', b'article'))
        self.assertEqual(outcome, 'organizer_reader_ready')
        self.assertEqual(entry['definition']['config']['document'], {'html_tag': 'article'})

    def test_section_with_a_second_level_title_acquires_the_same_scoped_reader(self):
        self.institution_link()
        body = BODY.replace(b'main', b'section').replace(b'h1', b'h2')
        entry, outcome, _ = self.acquire(body)
        self.assertEqual(outcome, 'organizer_reader_ready')
        self.assertEqual(entry['definition']['config']['document'], {'html_tag': 'section'})
        self.assertEqual(entry['definition']['config']['record_reader']['fields']['title'], {'tag': 'h2'})

    def test_unique_cms_class_scopes_listing_and_document_extraction_to_one_concurso(self):
        from collectors.document_html import DocumentHTML
        from collectors.protocols import parse_html
        self.institution_link()
        body = (b'<html><div class="side"><h2>Edital 99/2026</h2><a href="/unrelated.pdf">Edital</a></div>'
                b'<div class="edition-pane layout"><h2>Concurso publico Edital 01/2026</h2>'
                b'<a href="https://storage.example.org/edital.pdf">Edital de abertura</a></div></html>')
        entry, outcome, _ = self.acquire(body)
        self.assertEqual(outcome, 'organizer_reader_ready')
        config = entry['definition']['config']
        qualified_definition(entry)
        self.assertEqual(config['document'], {'html_tag': 'div', 'html_class': 'edition-pane'})
        self.assertEqual(config['listing_class'], 'edition-pane')
        records, metadata = parse_html(body, entry['definition'], entry['url'])
        self.assertEqual(metadata['exhaustion'], 'explicit_end')
        self.assertEqual(records[0]['observed_links'], [{'url': 'https://storage.example.org/edital.pdf', 'label': 'Edital de abertura'}])
        document = DocumentHTML(config['document']['html_class'], config['document']['html_tag'])
        document.feed(body.decode())
        self.assertNotIn('99/2026', ''.join(document.parts))
        self.assertEqual(document.links, ['https://storage.example.org/edital.pdf'])

    def test_cms_reader_cannot_use_different_listing_record_and_document_scopes(self):
        self.institution_link()
        body = b'<html><div class="edition"><h2>Edital 01/2026</h2><a href="/edital.pdf">Edital</a></div></html>'
        entry, outcome, _ = self.acquire(body)
        self.assertEqual(outcome, 'organizer_reader_ready')
        for component, key, value in (('config', 'listing_class', 'other'), ('document', 'html_class', 'other'),
                                     ('record', 'class', 'other'), ('document', 'html_tag', 'section')):
            with self.subTest(component=component, key=key):
                forged = copy.deepcopy(entry)
                config = forged['definition']['config']
                target = config if component == 'config' else config['document'] if component == 'document' else config['record_reader']['record']
                target[key] = value
                with self.assertRaises(ValueError):
                    qualified_definition(forged)

    def test_repeated_sections_can_use_a_unique_discovered_class(self):
        self.institution_link()
        body = (b'<html><section><h2>Noticias</h2></section><section class="current-edition">'
                b'<h3>Edital 01/2026</h3><a href="/edital.pdf">Edital</a></section></html>')
        entry, outcome, _ = self.acquire(body)
        self.assertEqual(outcome, 'organizer_reader_ready')
        self.assertEqual(entry['definition']['config']['document'], {'html_tag': 'section', 'html_class': 'current-edition'})

    def test_cms_reader_inventories_only_owned_attachments_after_activation(self):
        from app.ingestion_listing import request_listing
        self.institution_link()
        body = (b'<html><div class="aside"><h2>Edital 99/2026</h2><a href="/unrelated.pdf">Edital</a></div>'
                b'<div class="edition"><h2>Concurso publico Edital 01/2026</h2>'
                b'<a href="https://storage.example.org/edital.pdf">Edital de abertura</a></div></html>')
        entry, outcome, _ = self.acquire(body)
        self.assertEqual(outcome, 'organizer_reader_ready')
        set_route(self.repo, 'source:' + entry['id'], 'v2', 0, {'reason': 'isolated CMS endpoint acceptance cohort'})
        request_listing(self.repo, entry['id'], {**entry['definition'], 'registry_id': entry['id']})
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_listing']), '/unused/catalog.json'), 'idle')
        for kind in ('ingestion_admission', 'ingestion_inspection', 'ingestion_inspection_cpu', 'ingestion_admission', 'ingestion_container'):
            job = self.queue.claim([kind])
            self.assertIsNotNone(job, kind)
            self.assertNotIn(process_job(self.repo, self.queue, job, '/unused/catalog.json'), ('retry', 'superseded'))
        with self.repo.connection() as db:
            grants = db.execute('SELECT workspace_id,payload FROM ingestion_resource_grants').fetchall()
        self.assertEqual(len(grants), 1)
        self.assertEqual(grants[0]['workspace_id'], self.parent_workspace['id'])
        self.assertEqual(json.loads(grants[0]['payload'])['url'], 'https://storage.example.org/edital.pdf')

    def test_duplicate_cms_classes_and_unscoped_divs_are_not_guessed(self):
        self.institution_link()
        body = (b'<html><div class="content"><h2>Edital 01/2026</h2><a href="/edital.pdf">Edital</a></div>'
                b'<div class="content"><h2>Edital 02/2026</h2></div></html>')
        entry, outcome, _ = self.acquire(body)
        self.assertEqual(outcome, 'organizer_reader_blocked')
        self.assertIsNone(entry['definition'])

    def test_hidden_duplicate_class_cannot_leak_through_document_inspection(self):
        self.institution_link()
        body = (b'<html><div class="content"><h2>Edital 01/2026</h2><a href="/edital.pdf">Edital</a></div>'
                b'<div class="content" hidden><a href="/unrelated.pdf">Outra edicao</a></div></html>')
        entry, outcome, _ = self.acquire(body)
        self.assertEqual(outcome, 'organizer_reader_blocked')
        self.assertIsNone(entry['definition'])

    def test_conflicting_edition_headings_cannot_be_hidden_by_another_heading_level(self):
        self.institution_link()
        body = b'<html><main><h1>Edital 02/2026</h1><h2>Edital 01/2026</h2><a href="/edital.pdf">Edital</a></main></html>'
        entry, outcome, _ = self.acquire(body)
        self.assertEqual(outcome, 'organizer_reader_blocked')
        self.assertIsNone(entry['definition'])

    def test_a_javascript_shell_does_not_become_an_empty_verified_reader(self):
        self.institution_link()
        entry, outcome, _ = self.acquire(b'<html><main><div id="app">Loading...</div></main></html>')
        self.assertEqual(outcome, 'organizer_reader_blocked')
        self.assertTrue(authority_current(self.repo, entry['id']))
        self.assertIsNone(entry['definition'])
        self.assertEqual(entry['reader']['state'], 'broken')
        self.assertTrue(entry['reader_template']['config']['record_reader']['self_link'])

    def test_existing_browser_client_can_supply_a_scoped_rendered_page_and_retained_provenance(self):
        from collectors.browser_client import render_application_shell
        from collectors.namespaces import permission_fingerprint
        from test_browser_fallback import BrowserFallbackTest
        self.institution_link()
        BrowserFallbackTest.setUp(self)
        permission = {'roots': [], 'exact': [TARGET]}
        self.server.result.update(url=TARGET, html=BODY.decode(), hosts=['organizer.example.org'],
                                  permission_fingerprint=permission_fingerprint(permission))
        shell = b'<html><body><div id="app"></div><script src="/app.js"></script></body></html>'
        def rendered(url, **options):
            return render_application_shell(url, shell, options['limit'], permission=options['permission'])
        with patch('app.ingestion_organizer_acquisition.fetch', side_effect=rendered):
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_organizer_acquire']), '/unused/catalog.json'), 'organizer_reader_ready')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM registry_sources WHERE " + self.repo._json_field(db, 'payload', 'kind') + "='organizer'").fetchone()
        receipt = json.loads(row['payload'])['protocol_validation']['pages'][0]
        self.assertEqual(receipt['browser_evidence']['url'], TARGET)
        self.assertEqual(receipt['browser_evidence']['hosts'], ['organizer.example.org'])
        self.assertEqual(self.server.requests, [{'url': TARGET, 'permission': permission}])

    def test_denied_browser_dependency_remains_visible_without_broader_authority(self):
        from collectors.browser_client import RenderedBody
        self.institution_link()
        denied = {'items': [{'reason': 'permission_denied', 'url': 'https://api.example.org/events/one'}]}
        body = RenderedBody(b'<html><main>Loading</main></html>',
            {'url': TARGET, 'denied_dependencies': denied})
        entry, outcome, fetch = self.acquire(body)
        self.assertEqual(outcome, 'organizer_reader_blocked')
        self.assertEqual(entry['protocol_validation']['reason'], 'organizer_render_dependency_denied')
        self.assertEqual(entry['protocol_validation']['pages'][0]['browser_evidence']['denied_dependencies'], denied)
        self.assertEqual(fetch.call_args.kwargs['permission'], {'roots': [], 'exact': [TARGET]})
        self.assertIsNone(entry['definition'])

    def test_browser_timeout_preserves_retry_and_succeeds_after_renderer_recovers(self):
        from urllib.error import URLError
        self.institution_link()
        job = self.queue.claim(['ingestion_organizer_acquire'])
        with patch('app.ingestion_organizer_acquisition.fetch', side_effect=URLError('renderer timeout')):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'retry')
        stored = self.queue.get(job['job_key'])
        self.assertEqual(stored['state'], 'queued')
        self.assertIn('renderer timeout', stored['last_error'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
        entry, outcome, _ = self.acquire()
        self.assertEqual(outcome, 'organizer_reader_ready')
        self.assertTrue(authority_current(self.repo, entry['id']))
        self.assertIsNone(self.queue.get(job['job_key'])['last_error'])

    def test_real_event_recipe_is_discovered_from_scoped_browser_evidence(self):
        import hashlib
        from collectors.browser_client import RenderedBody
        from collectors.http_cache import _ResponseBody
        from test_ingestion_c09_cgu_replay import recent_capture, receipt_url
        args = recent_capture()
        page, script, dom, capture = args[1], args[2], args[3], args[6]
        witness = capture['cache_buster']['observed_dependency']
        initial = RenderedBody(b'<html>Application shell</html>', {'url': receipt_url(),
            'denied_dependencies': {'items': [witness], 'truncated': False}})
        self.institution_link(target=receipt_url())
        job = self.queue.claim(['ingestion_organizer_acquire'])
        seen = []
        def fetch(url, **options):
            seen.append((url, options))
            if url == receipt_url():
                return page if options.get('headers') else initial
            if url == args[0]['script']['url']:
                return script
            raw = b'other application bundle'
            return _ResponseBody(raw, {'url': url, 'final_url': url, 'status': 200, 'checked_at': 1,
                'sha256': hashlib.sha256(raw).hexdigest(), 'content_type': 'application/javascript'})
        with patch('app.ingestion_organizer_acquisition.fetch', side_effect=fetch), patch(
                'app.ingestion_organizer_event_discovery.render_application_shell', return_value=dom):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'organizer_reader_ready')
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM registry_sources WHERE " + self.repo._json_field(db, 'payload', 'kind') + "='organizer'").fetchone()
        entry = json.loads(row['payload'])
        reader = entry['definition']['config']['record_reader']
        self.assertEqual(reader['mode'], 'auxiliary_event')
        self.assertEqual(reader['descriptor']['endpoint_url'], args[0]['endpoint_url'])
        self.assertEqual(entry['protocol_validation']['reason'], 'organizer_exact_event_verified')
        self.assertTrue(all(options['permission']['roots'] == [] for _, options in seen))
        self.assertEqual(len(entry['protocol_validation']['pages'][0]['event_capture']['auxiliary_map']), 1)

    def test_revocation_during_the_request_cannot_commit_reader_readiness(self):
        self.institution_link()
        registry = SourceRegistry(self.repo)
        def revoke(url, **options):
            parent = registry.get(self.parent_source)
            parent['authority_status'] = 'rejected'
            registry.revise(parent, parent['revision'], 'fixture revoke during request')
            return BODY
        with patch('app.ingestion_organizer_acquisition.fetch', side_effect=revoke):
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_organizer_acquire']), '/unused/catalog.json'), 'superseded')
        with self.repo.connection() as db:
            key = db.execute("SELECT id FROM registry_sources WHERE " + self.repo._json_field(db, 'payload', 'kind') + "='organizer'").fetchone()[0]
        self.assertFalse(authority_current(self.repo, key))
        self.assertIsNone(registry.get(key)['definition'])

    def test_another_edital_on_a_reused_page_does_not_validate_the_reader(self):
        self.institution_link()
        entry, outcome, _ = self.acquire(BODY.replace(b'01/2026', b'02/2026'))
        self.assertEqual(outcome, 'organizer_reader_blocked')
        self.assertIsNone(entry['definition'])

    def test_administrator_rejection_during_the_request_cannot_be_overwritten(self):
        self.institution_link()
        job = self.queue.claim(['ingestion_organizer_acquire'])
        registry = SourceRegistry(self.repo)
        observed = []
        def reject(url, **options):
            with self.repo.connection() as db:
                key = db.execute("SELECT id FROM registry_sources WHERE " + self.repo._json_field(db, 'payload', 'kind') + "='organizer'").fetchone()[0]
            candidate = registry.get(key)
            candidate['authority_status'] = 'rejected'
            registry.revise(candidate, candidate['revision'], 'fixture administrator rejection')
            observed.append(key)
            return BODY
        with patch('app.ingestion_organizer_acquisition.fetch', side_effect=reject):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'retry')
        candidate = registry.get(observed[0])
        self.assertEqual(candidate['authority_status'], 'rejected')
        self.assertIsNone(candidate['definition'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
        with patch('app.ingestion_organizer_acquisition.fetch') as fetch:
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_organizer_acquire']), '/unused/catalog.json'), 'organizer_rejection_preserved')
            fetch.assert_not_called()
        self.assertIsNone(self.queue.get(job['job_key'])['last_error'])

    def test_missing_job_repair_is_scoped_and_does_not_repeat_finished_acquisition(self):
        self.institution_link()
        with self.repo.connection() as db:
            db.execute("DELETE FROM worker_jobs WHERE kind='ingestion_organizer_acquire'")
        self.assertEqual(dispatch_organizer_acquisitions(self.repo, {'unselected'}), [])
        self.assertEqual(len(dispatch_organizer_acquisitions(self.repo, {self.parent_source}, limit=1)), 1)
        self.assertEqual(dispatch_organizer_acquisitions(self.repo, {self.parent_source}, limit=1), [])
        self.assertEqual(self.acquire()[1], 'organizer_reader_ready')
        self.assertEqual(dispatch_organizer_acquisitions(self.repo, {self.parent_source}, limit=1), [])

    def test_periodic_validation_is_deferred_before_the_first_network_request(self):
        self.institution_link()
        def inspect_registration(url, **options):
            with self.repo.connection() as db:
                row = db.execute('''SELECT task.next_check_at,source.next_check_at AS endpoint_check_at,source.payload FROM source_validation_tasks task
                    JOIN registry_sources source ON source.id=task.source_id WHERE source.url=?''', (TARGET,)).fetchone()
            self.assertGreater(row['next_check_at'], int(time.time()))
            self.assertGreater(row['endpoint_check_at'], int(time.time()))
            self.assertTrue(json.loads(row['payload'])['reader_template']['config']['record_reader']['self_link'])
            return BODY
        with patch('app.ingestion_organizer_acquisition.fetch', side_effect=inspect_registration):
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_organizer_acquire']), '/unused/catalog.json'), 'organizer_reader_ready')

    def test_parent_revocation_before_acquisition_performs_no_network_or_registration(self):
        self.institution_link()
        registry = SourceRegistry(self.repo)
        parent = registry.get(self.parent_source)
        parent['authority_status'] = 'rejected'
        registry.revise(parent, parent['revision'], 'fixture revoke parent')
        with patch('app.ingestion_organizer_acquisition.fetch') as fetch:
            self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_organizer_acquire']), '/unused/catalog.json'), 'superseded')
            fetch.assert_not_called()
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM registry_sources WHERE " + self.repo._json_field(db, 'payload', 'kind') + "='organizer'").fetchone()[0], 0)

    def test_parent_revocation_after_validation_removes_authority(self):
        self.institution_link()
        entry, _, _ = self.acquire()
        registry = SourceRegistry(self.repo)
        parent = registry.get(self.parent_source)
        parent['authority_status'] = 'rejected'
        registry.revise(parent, parent['revision'], 'fixture revoke parent')
        self.assertFalse(authority_current(self.repo, entry['id']))

    def test_query_tenant_and_exact_reader_namespace_cannot_be_broadened(self):
        self.institution_link(target=TARGET + '?id=one')
        entry, outcome, _ = self.acquire()
        self.assertEqual(outcome, 'organizer_reader_ready')
        self.assertEqual(entry['definition']['config']['namespace_query'], {'id': 'one'})
        for key, value in (('path_prefix', '/concursos'), ('url', TARGET + '?id=other'), ('allowed_hosts', ['organizer.example.org', 'other.example.org'])):
            forged = copy.deepcopy(entry)
            forged['definition'][key] = value
            with self.assertRaises(ValueError):
                qualified_definition(forged)

    def test_same_link_revision_has_one_acquisition_job(self):
        self.institution_link()
        with transaction(self.repo) as db:
            link = db.execute('SELECT id FROM ingestion_organizer_links').fetchone()[0]
            request_organizer_acquisition(db, self.repo, link)
            request_organizer_acquisition(db, self.repo, link)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_organizer_acquire'").fetchone()[0], 1)

    def test_new_acquisition_policy_rechecks_a_previously_blocked_endpoint(self):
        with patch('app.ingestion_organizer_acquisition.ACQUISITION_POLICY', 1):
            self.institution_link()
            entry, outcome, _ = self.acquire(b'<html><div id="app">Loading...</div></html>')
            self.assertEqual(outcome, 'organizer_reader_blocked')
            self.assertIsNone(entry['definition'])
        self.assertEqual(len(dispatch_organizer_acquisitions(self.repo, {self.parent_source})), 1)
        body = b'<html><div class="edition"><h2>Concurso publico Edital 01/2026</h2><a href="/edital.pdf">Edital</a></div></html>'
        entry, outcome, fetch = self.acquire(body)
        self.assertEqual(outcome, 'organizer_reader_ready')
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(dispatch_organizer_acquisitions(self.repo, {self.parent_source}), [])

    def test_long_institution_labels_fit_the_existing_source_contract(self):
        self.institution_link()
        registry = SourceRegistry(self.repo)
        parent = registry.get(self.parent_source)
        parent['label'] = 'Instituicao ' * 13
        registry.revise(parent, parent['revision'], 'fixture long display label')
        entry, outcome, _ = self.acquire()
        self.assertEqual(outcome, 'organizer_reader_ready')
        self.assertTrue(entry['label'].startswith('Banca · '))
        self.assertLessEqual(len(entry['label']), 160)


class AcquisitionSqliteTest(AcquisitionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class AcquisitionPostgresTest(AcquisitionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
