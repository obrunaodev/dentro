from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from app.bootstrap_discovery import initialize_discovery
from app.discovery_provider import provider_websites
from app.discovery_registry import DiscoveryRegistry
from app.dispatcher import dispatch_discovery
from app.job_queue import JobQueue, LeaseLost
from app.source_discovery import discover_target
from app.source_registry import SourceRegistry
from app.source_validation import VALIDATOR_VERSION, validate_candidate
from platform_fixtures import seed_registry


class SourceDiscoveryTest(unittest.TestCase):
    def test_website_limit_does_not_discard_or_starve_later_provider_roots(self):
        policy = {**self.policy, 'max_websites': 1, 'max_pages': 1}
        with self.repo.connection() as db:
            db.execute('UPDATE reference_datasets SET payload=? WHERE name=?', (json.dumps(policy), 'discovery_policy.json'))
        body = json.loads(self.provider_body())
        original = body['results']['bindings'][0]
        body['results']['bindings'] = [original, {**original, 'website': {'value': 'https://second.example.org'}}]
        with patch('app.discovery_provider.fetch', return_value=json.dumps(body).encode()), \
                patch('app.source_discovery.fetch', side_effect=URLError('First website offline')):
            discover_target(self.repo, self.target_id, self.job())
        stored = self.targets.get(self.target_id)
        self.assertEqual(len(stored['result']['frontiers']), 2)
        self.assertEqual(stored['result']['frontiers'][0]['website']['url'], 'https://second.example.org')
        self.assertLessEqual(stored['next_check_at'], int(time.time()) + 61)
        self.queue.finish(self.queue.get('test-job'))
        with patch('app.discovery_provider.fetch', side_effect=AssertionError('Do not restart lookup')), \
                patch('app.source_discovery.fetch', return_value=b'<main>Publicacoes oficiais</main>') as fetcher:
            discover_target(self.repo, self.target_id, self.job())
        self.assertEqual(fetcher.call_args.args[0], 'https://second.example.org')

    def test_discovery_resumes_unvisited_navigation_instead_of_restarting(self):
        policy = {**self.policy, 'max_pages': 2}
        with self.repo.connection() as db:
            db.execute('UPDATE reference_datasets SET payload=? WHERE name=?', (json.dumps(policy), 'discovery_policy.json'))
        pages = {'https://city.example.org': b'<main><a href="/one">Transparencia</a><a href="/two">Publicacoes</a></main>',
                 'https://city.example.org/one': b'<main>Transparencia</main>',
                 'https://city.example.org/two': b'<main><a href="https://diary.example.org">Diario Oficial</a></main>',
                 'https://diary.example.org': b'<main>Publicacoes oficiais</main>'}
        with patch('app.discovery_provider.fetch', return_value=self.provider_body()), \
                patch('app.source_discovery.fetch', side_effect=lambda url, **kwargs: pages[url]):
            discover_target(self.repo, self.target_id, self.job())
        stored = self.targets.get(self.target_id)
        self.assertEqual(stored['result']['frontiers'][0]['pending'], [['https://city.example.org/two', 1]])
        self.queue.finish(self.queue.get('test-job'))
        with patch('app.discovery_provider.fetch', side_effect=AssertionError('Provider must not restart')), \
                patch('app.source_discovery.fetch', side_effect=lambda url, **kwargs: pages[url]) as fetcher:
            discover_target(self.repo, self.target_id, self.job())
        self.assertEqual([call.args[0] for call in fetcher.call_args_list],
                         ['https://city.example.org/two', 'https://diary.example.org'])
        self.assertEqual(self.registry.pending()[0]['url'], 'https://diary.example.org')

    def test_known_institution_discovery_does_not_require_an_external_provider(self):
        from app.source_discovery import _find_websites
        target = {**self.target, 'kind': 'institution', 'initial_urls': ['https://institution.example.org/']}
        with patch('app.discovery_provider.fetch', side_effect=AssertionError('Unexpected provider request')):
            websites, evidence, errors = _find_websites(target, self.policy)
        self.assertEqual(websites[0]['url'], target['initial_urls'][0])
        self.assertEqual((evidence, errors), ([], []))

    def test_institution_html_navigation_activates_discovery_without_claiming_extraction(self):
        candidate = self.registry.get('publisher_fixture')
        candidate.update(kind='institution', definition=None)
        self.registry.revise(candidate, candidate['revision'], 'institution_fixture')
        body = ('<main><h1>Concursos públicos</h1><p>' + 'Publicações oficiais e informações de seleção. ' * 5
                + '</p><a href="/concursos/2026">Edital de abertura 2026</a></main>').encode()
        with patch('app.source_validation.fetch', return_value=body):
            result = validate_candidate(self.repo, candidate['id'], self.job('source_validation', {'source_id': candidate['id']}))
        entry = self.registry.get(candidate['id'])
        self.assertEqual(result['status'], 'navigation_validated')
        self.assertFalse(entry['protocol_validation']['document_extraction_verified'])
        self.assertEqual(entry['definition']['allowed_hosts'], ['publisher.example.org'])
        self.assertEqual(entry['definition']['role'], 'institution')
        self.assertTrue(entry['definition']['config']['include_root'])

    def test_institution_without_contest_navigation_stays_unreadable(self):
        from app.source_validation import probe_source
        candidate = {**self.registry.get('publisher_fixture'), 'kind': 'institution', 'definition': None}
        body = ('<main>Portal oficial. ' + 'Serviços públicos e transparência. ' * 10 + '</main>').encode()
        with patch('app.source_validation.fetch', return_value=body):
            result = probe_source(candidate, self.policy, {})
        self.assertEqual(result['status'], 'unsupported')
        self.assertNotIn('proposed_definition', candidate)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = LocalRepository(str(Path(self.directory.name) / 'discovery.db'))
        seed_registry(self.repo, self.directory.name)
        policy = json.loads((Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json').read_text())
        policy['request_interval_seconds'] = 0
        policy['official_directories'] = []
        self.policy_path = Path(self.directory.name) / 'discovery_policy.json'
        self.policy_path.write_text(json.dumps(policy))
        initialize_discovery(self.repo, self.policy_path)
        self.policy = policy
        self.targets = DiscoveryRegistry(self.repo)
        self.registry = SourceRegistry(self.repo)
        self.queue = JobQueue(self.repo)
        self.target_id = 'municipal:1100001:executive'
        self.target = self.targets.get(self.target_id)['payload']
        archive = patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name})
        archive.start()
        self.addCleanup(archive.stop)

    def job(self, kind='discovery', payload=None):
        self.queue.enqueue(kind, 'test-job', {'target_id': self.target_id} if payload is None else payload)
        return self.queue.claim([kind])

    def provider_body(self, url='https://city.example.org'):
        return json.dumps({'results': {'bindings': [{'website': {'value': url},
            'institution': {'value': 'http://www.wikidata.org/entity/Q1'},
            'municipalityCode': {'value': '1100001'}}]}}).encode()

    def test_legacy_policy_gains_autonomous_discovery_without_replacing_limits(self):
        policy = self.registry.dataset('discovery_policy.json')
        policy['territory_branches']['state'].remove('independent')
        policy['providers'][0]['institution_patterns'].pop('independent')
        with self.repo.connection() as db:
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
        initialize_discovery(self.repo, self.policy_path)
        upgraded = self.registry.dataset('discovery_policy.json')
        self.assertIn('independent', upgraded['territory_branches']['state'])
        self.assertEqual(upgraded['request_interval_seconds'], 0)
        self.assertIsNotNone(self.targets.get('state:11:independent'))

    def test_autonomous_provider_uses_the_target_state(self):
        from urllib.parse import parse_qs, urlsplit
        target = self.targets.get('state:11:independent')['payload']
        with patch('app.discovery_provider.fetch', return_value=self.provider_body()) as fetcher:
            websites, _ = provider_websites(target, self.policy['providers'][0], 15)
        query = parse_qs(urlsplit(fetcher.call_args.args[0]).query)['query'][0]
        self.assertIn('BR-AA', query)
        self.assertIn('Ministério Público|Defensoria Pública', query)
        self.assertEqual(websites[0]['url'], 'https://city.example.org')

    def discover(self):
        pages = {'https://city.example.org': b'<a href="/transparency">Transparencia</a>',
                 'https://city.example.org/transparency': b'<a href="https://diary.example.org">Diario Oficial</a>',
                 'https://diary.example.org': b'<a href="/edition.pdf">Edicao atual</a>'}
        with patch('app.discovery_provider.fetch', return_value=self.provider_body()), \
                patch('app.source_discovery.fetch', side_effect=lambda url, **kwargs: pages[url]):
            result = discover_target(self.repo, self.target_id, self.job())
        self.queue.finish(self.queue.get('test-job'))
        return result

    def test_bootstrap_is_additive_and_does_not_require_seed_files_after_first_import(self):
        original = self.targets.get(self.target_id)
        self.assertEqual(sum(row['count'] for row in self.targets.summary()), 6)
        self.assertEqual(self.targets.get('state:11:executive')['status'], 'source_known')
        initialize_discovery(self.repo, '/absent/discovery-policy.json')
        self.assertEqual(self.targets.get(self.target_id), original)
        self.assertEqual(len(self.targets.due(int(time.time()))), 6)

    def test_label_upgrade_revisits_old_roots_without_repeating_provider_lookup(self):
        from app.source_discovery import _resume_websites
        previous = {'lookup_checked_at': int(time.time()), 'frontiers': [{
            'website': {'url': 'https://official.example.org'},
            'pending': [['https://official.example.org/later', 1]], 'seen': ['https://official.example.org']} ]}
        with patch('app.discovery_provider.fetch', side_effect=AssertionError('Keep existing provider evidence')):
            frontiers, _, _, _ = _resume_websites(self.repo, self.target, self.policy, previous)
        self.assertEqual(frontiers[0]['pending'], [['https://official.example.org', 0]])
        self.assertEqual(frontiers[0]['seen'], [])

    def test_known_gazette_does_not_end_periodic_territory_research(self):
        known = 'state:11:executive'
        self.assertIn(known, self.targets.due(int(time.time())))
        with self.repo.connection() as db:
            db.execute('UPDATE discovery_targets SET next_check_at=? WHERE id=?', (int(time.time()) + 3600, known))
        self.assertNotIn(known, self.targets.due(int(time.time())))

    def test_unresolved_locality_is_researched_without_a_preexisting_publisher_url(self):
        self.assertEqual(self.target['initial_urls'], [])
        result = self.discover()
        self.assertEqual(result['status'], 'needs_review')
        stored = self.targets.get(self.target_id)
        self.assertEqual(stored['attempts'], 1)
        self.assertGreater(stored['next_check_at'], int(time.time()))
        self.assertTrue(stored['result']['provider_evidence'][0]['archive_key'])
        candidate = self.registry.get(stored['result']['candidate_ids'][0])
        self.assertEqual(candidate['url'], 'https://diary.example.org')
        self.assertEqual(candidate['geography']['municipality_id'], '1100001')
        self.assertEqual(candidate['authority_status'], 'pending')
        self.assertIsNone(candidate['definition'])
        self.assertEqual(self.registry.summary()['sources'], 1)
        self.assertTrue(candidate['discovery_evidence']['official_link']['archive_key'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_validation_tasks').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_attempts').fetchone()[0], 1)

    def test_repeated_discovery_keeps_attempt_history_without_duplicate_candidates(self):
        self.discover()
        self.discover()
        self.assertEqual(self.targets.get(self.target_id)['attempts'], 2)
        self.assertEqual(len(self.registry.pending()), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_attempts').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_validation_tasks').fetchone()[0], 1)

    def test_failed_pages_count_toward_the_request_budget(self):
        policy = {**self.policy, 'max_pages': 2}
        with self.repo.connection() as db:
            db.execute('UPDATE reference_datasets SET payload=? WHERE name=?', (json.dumps(policy), 'discovery_policy.json'))
        def website(url, **kwargs):
            if url == 'https://city.example.org':
                return b'<a href="/one">Transparencia</a><a href="/two">Transparencia</a>'
            raise URLError('Unavailable')
        with patch('app.discovery_provider.fetch', return_value=self.provider_body()), \
                patch('app.source_discovery.fetch', side_effect=website) as fetcher:
            discover_target(self.repo, self.target_id, self.job())
        self.assertEqual(fetcher.call_count, 2)
        self.assertEqual(len(self.targets.get(self.target_id)['result']['visited_urls']), 2)

    def test_no_search_results_remain_unresolved_without_constructed_urls(self):
        with patch('app.discovery_provider.fetch', return_value=b'{"results":{"bindings":[]}}'), \
                patch('app.source_discovery.fetch', side_effect=AssertionError('Unexpected website request')):
            result = discover_target(self.repo, self.target_id, self.job())
        self.assertEqual(result['status'], 'unresolved')
        self.assertEqual(self.targets.get(self.target_id)['result']['candidate_ids'], [])
        self.assertEqual(self.registry.pending(), [])

    def test_provider_failure_is_observable_and_retried_later(self):
        with patch('app.discovery_provider.fetch', side_effect=URLError('Unavailable')):
            result = discover_target(self.repo, self.target_id, self.job())
        self.assertEqual(result['status'], 'blocked')
        stored = self.targets.get(self.target_id)
        self.assertEqual(stored['result']['errors'][0]['error'], 'URLError')
        self.assertGreater(stored['next_check_at'], int(time.time()))

    def test_provider_rejects_private_urls_and_invalid_identifiers(self):
        with patch('app.discovery_provider.fetch', return_value=self.provider_body('https://127.0.0.1/private')):
            websites, _ = provider_websites(self.target, self.policy['providers'][0], 15)
        self.assertEqual(websites, [])
        with self.assertRaises(ValueError), patch('app.discovery_provider.fetch', side_effect=AssertionError('Unexpected I/O')):
            provider_websites({**self.target, 'municipality_id': '" } UNION {'}, self.policy['providers'][0], 15)

    def test_malformed_provider_response_is_not_treated_as_empty_success(self):
        with patch('app.discovery_provider.fetch', return_value=b'{"results":{"bindings":{}}}'):
            result = discover_target(self.repo, self.target_id, self.job())
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(self.targets.get(self.target_id)['result']['errors'][0]['error'], 'ValueError')

    def test_expired_job_cannot_persist_discovery_results(self):
        job = self.job()
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        with patch('app.discovery_provider.fetch', return_value=b'{"results":{"bindings":[]}}'), self.assertRaises(LeaseLost):
            discover_target(self.repo, self.target_id, job)
        self.assertEqual(self.targets.get(self.target_id)['attempts'], 0)

    def test_dispatcher_enqueues_missing_targets_and_validation_as_separate_job_kinds(self):
        self.discover()
        jobs = dispatch_discovery(self.repo, self.queue, int(time.time()))
        self.assertEqual(len(jobs), 6)
        self.assertIsNotNone(self.queue.claim(['source_validation']))
        self.assertIsNotNone(self.queue.claim(['discovery']))
        self.assertEqual(dispatch_discovery(self.repo, self.queue, int(time.time())), [])

    def test_sample_validation_proposes_a_mapping_without_approving_the_publisher(self):
        self.discover()
        candidate = self.registry.pending()[0]
        job = self.job('source_validation', {'source_id': candidate['id']})
        def response(url, **kwargs):
            return b'%PDF-1.4 sample' if url.endswith('.pdf') else b'<a href="/edition.pdf">Edicao</a>'
        text = 'Diario Oficial 31/10/2026. ' + 'Publicacao oficial com atos administrativos. ' * 6
        with patch('app.source_validation.fetch', side_effect=response), \
                patch('app.source_validation.extract_pdf', return_value=('extracted', [{'page': 1, 'text': text}])):
            result = validate_candidate(self.repo, candidate['id'], job)
        self.assertEqual(result['status'], 'sample_validated')
        current = self.registry.get(candidate['id'])
        self.assertEqual(current['authority_status'], 'pending')
        self.assertIsNone(current['definition'])
        self.assertEqual(current['proposed_definition']['adapter'], 'html')
        self.assertIn('.pdf', current['proposed_definition']['config']['include_terms'])
        self.assertFalse(current['protocol_validation']['historical_coverage_verified'])

    def test_hidden_pdf_query_is_validated_and_proposed_to_the_actual_collector(self):
        self.discover()
        candidate = self.registry.pending()[0]
        text = 'Diario Oficial 31/10/2026. ' + 'Publicacao oficial de atos administrativos. ' * 6
        with patch('app.source_validation.fetch', side_effect=[b'<input type="hidden" value="https://files.example.org/?i=edition.pdf">', b'%PDF-1.4 sample']), \
                patch('app.source_validation.extract_pdf', return_value=('extracted', [{'page': 1, 'text': text}])):
            result = validate_candidate(self.repo, candidate['id'], self.job('source_validation', {'source_id': candidate['id']}))
        entry = self.registry.get(candidate['id'])
        self.assertEqual(result['status'], 'sample_validated')
        self.assertEqual(entry['protocol_validation']['validator_version'], VALIDATOR_VERSION)
        self.assertTrue(entry['proposed_definition']['config']['publication_links'])
        self.assertIn('files.example.org', entry['proposed_definition']['allowed_hosts'])

    def test_one_bad_download_does_not_hide_another_readable_sample(self):
        self.discover()
        candidate = self.registry.pending()[0]
        text = 'Diario Oficial 31/10/2026. ' + 'Publicacao oficial de atos administrativos. ' * 6
        with patch('app.source_validation.fetch', side_effect=[b'<a href="/one.pdf">Edicao</a><a href="/two.pdf">Edicao</a>', b'not a PDF', b'%PDF-1.4 sample']), \
                patch('app.source_validation.extract_pdf', return_value=('extracted', [{'page': 1, 'text': text}])):
            result = validate_candidate(self.repo, candidate['id'], self.job('source_validation', {'source_id': candidate['id']}))
        self.assertEqual(result['status'], 'sample_validated')
        self.assertEqual(len(self.registry.get(candidate['id'])['protocol_validation']['errors']), 1)

    def test_a_search_manual_cannot_supply_publication_validation(self):
        self.discover()
        candidate = self.registry.pending()[0]
        with patch('app.source_validation.fetch', return_value=b'<a href="/guia_para_pesquisa.pdf">Guia do Diario Oficial</a>'):
            result = validate_candidate(self.repo, candidate['id'], self.job('source_validation', {'source_id': candidate['id']}))
        self.assertEqual(result['status'], 'unsupported')
        self.assertEqual(self.registry.get(candidate['id'])['protocol_validation']['reason'], 'no_supported_document_links')
        self.assertNotIn('proposed_definition', self.registry.get(candidate['id']))

    def test_navigation_reaches_editions_before_unrelated_navigation_pdfs(self):
        self.discover()
        candidate = self.registry.pending()[0]
        pages = {'https://diary.example.org': b'<a href="/organisation.pdf">Organograma</a><a href="/editions">Edicoes do Diario Oficial</a>',
                 'https://diary.example.org/editions': b'<a href="/edition.pdf">Edicao do Diario Oficial</a>',
                 'https://diary.example.org/edition.pdf': b'%PDF-1.4 sample'}
        text = 'Diario Oficial 31/10/2026. ' + 'Publicacao oficial de atos administrativos. ' * 6
        with patch('app.source_validation.fetch', side_effect=lambda url, **kwargs: pages[url]) as network, \
                patch('app.source_validation.extract_pdf', return_value=('extracted', [{'page': 1, 'text': text}])):
            result = validate_candidate(self.repo, candidate['id'], self.job('source_validation', {'source_id': candidate['id']}))
        self.assertEqual(result['status'], 'sample_validated')
        self.assertNotIn('https://diary.example.org/organisation.pdf', [call.args[0] for call in network.call_args_list])

    def test_failed_validation_queues_repair_and_preserves_network_reason(self):
        self.discover()
        candidate = self.registry.pending()[0]
        with patch('app.source_validation.fetch', side_effect=URLError('certificate hostname mismatch')):
            validate_candidate(self.repo, candidate['id'], self.job('source_validation', {'source_id': candidate['id']}))
        entry = self.registry.get(candidate['id'])
        self.assertEqual(entry['protocol_validation']['errors'][0]['message'], 'certificate hostname mismatch')
        self.assertEqual(self.queue.get('source_repair:' + candidate['id'])['state'], 'queued')

    def test_javascript_only_portal_remains_unsupported(self):
        self.discover()
        candidate = self.registry.pending()[0]
        with patch('app.source_validation.fetch', return_value=b'<div id="app"></div><script src="main.js"></script>'):
            result = validate_candidate(self.repo, candidate['id'], self.job('source_validation', {'source_id': candidate['id']}))
        self.assertEqual(result['status'], 'unsupported')
        self.assertNotIn('proposed_definition', self.registry.get(candidate['id']))

    def test_scanned_document_is_flagged_for_ocr(self):
        self.discover()
        candidate = self.registry.pending()[0]
        with patch('app.source_validation.fetch', side_effect=[b'<a href="/edition.pdf">Edicao</a>', b'%PDF-1.4 scanned']), \
                patch('app.source_validation.extract_pdf', return_value=('needs_ocr', [])):
            result = validate_candidate(self.repo, candidate['id'], self.job('source_validation', {'source_id': candidate['id']}))
        self.assertEqual(result['status'], 'needs_ocr')
        self.assertIsNone(self.registry.get(candidate['id'])['definition'])

    def test_official_directory_resumes_detail_pages_without_repeating_completed_entries(self):
        directory_id = 'directory:test-courts'
        definition = {'id': 'test-courts', 'url': 'https://directory.jus.br/', 'jurisdiction': 'federal',
            'branch': 'judiciary', 'entry_tag': 'body', 'host_suffixes': ['.jus.br'],
            'exclude_labels': '^$', 'detail_pages': True}
        policy = self.registry.dataset('discovery_policy.json')
        policy['official_directories'], policy['max_pages'] = [definition], 1
        with self.repo.connection() as db:
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
            db.execute("INSERT INTO discovery_targets(id,payload,status) VALUES (?,?,'unresolved')",
                (directory_id, json.dumps({'kind': 'directory', 'directory_id': 'test-courts'})))
        pages = {'https://directory.jus.br/': b'<body><a href="/one">Tribunal (TRF1)</a><a href="/two">Tribunal (TRF2)</a></body>',
                 'https://directory.jus.br/one': b'<a href="https://trf1.jus.br/">https://trf1.jus.br/</a>',
                 'https://directory.jus.br/two': b'<a href="https://trf2.jus.br/">https://trf2.jus.br/</a>'}
        with patch('app.institution_inventory.fetch', side_effect=lambda url, **kwargs: pages[url]):
            first = discover_target(self.repo, directory_id, self.job('institution_discovery', payload={'target_id': directory_id}))
        self.queue.finish(self.queue.get('test-job'))
        self.assertEqual(first['pending_detail_urls'], ['https://directory.jus.br/two'])
        with patch('app.institution_inventory.fetch', side_effect=lambda url, **kwargs: pages[url]) as requests:
            second = discover_target(self.repo, directory_id, self.job('institution_discovery', payload={'target_id': directory_id}))
        self.assertEqual([call.args[0] for call in requests.call_args_list],
                         ['https://directory.jus.br/', 'https://directory.jus.br/two'])
        self.assertTrue(second['complete_scan'])
        self.assertEqual(len(second['candidate_ids']), 2)
        self.assertFalse(second['complete'])

    def test_failed_legacy_directory_records_blocked_and_retains_checkpoint(self):
        directory_id = 'directory:test-failure'
        definition = {'id': 'test-failure', 'url': 'https://directory.jus.br/', 'jurisdiction': 'federal',
            'branch': 'judiciary', 'entry_tag': 'body', 'host_suffixes': ['.jus.br'],
            'exclude_labels': '^$', 'detail_pages': True}
        policy = self.registry.dataset('discovery_policy.json')
        policy['official_directories'] = [definition]
        previous = {'processed_detail_urls': ['https://directory.jus.br/one'], 'inventory_version': 5,
                    'complete_scan': False, 'complete': False, 'sha256': 'old-digest'}
        with self.repo.connection() as db:
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
            db.execute("INSERT INTO discovery_targets(id,payload,status,result) VALUES (?,?,'needs_review',?)",
                (directory_id, json.dumps({'kind': 'directory', 'directory_id': 'test-failure'}), json.dumps(previous)))
        with patch('app.institution_inventory.fetch', side_effect=URLError('offline')):
            result = discover_target(self.repo, directory_id, self.job('institution_discovery', payload={'target_id': directory_id}))
        self.assertEqual(result['last_failure']['error'], 'URLError')
        saved = self.targets.get(directory_id)
        self.assertEqual(saved['status'], 'blocked')
        self.assertEqual(saved['result']['processed_detail_urls'], previous['processed_detail_urls'])
        self.assertFalse(saved['result']['complete'])

    def test_institution_jobs_have_a_separate_consumer_from_old_locality_jobs(self):
        from app.discovery_registry import discovery_job
        kind, key = discovery_job('institution:official', 'institution')
        self.assertEqual(kind, 'institution_discovery')
        self.queue.enqueue('discovery', 'old-locality', {'target_id': self.target_id}, available_at=1)
        self.queue.enqueue(kind, key, {'target_id': 'institution:official'})
        self.assertEqual(self.queue.claim(['institution_discovery'])['job_key'], key)

    def test_directory_reuses_the_existing_registry_identity(self):
        from app.institution_inventory import discover_directory
        with self.repo.connection() as db:
            identity = db.execute('SELECT id FROM registry_sources ORDER BY id LIMIT 1').fetchone()['id']
        source = self.registry.get(identity)
        source.update(kind='institution', definition=None)
        self.registry.revise(source, source['revision'], 'existing institution fixture')
        definition = {'id': 'existing', 'url': 'https://directory.gov.br/', 'jurisdiction': source['jurisdiction'],
            'state': source['geography']['state'], 'branch': source['branch'], 'entry_tag': 'h3',
            'host_suffixes': ['.org'], 'exclude_labels': '^$'}
        policy = {**self.policy, 'official_directories': [definition]}
        body = f'<h3><a href="{source["url"]}">Existing institution</a></h3>'.encode()
        with patch('app.institution_inventory.fetch', return_value=body):
            result = discover_directory(self.repo, {'directory_id': 'existing'}, policy, self.job())
        self.assertEqual(result['candidate_ids'], [source['id']])
