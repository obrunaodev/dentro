"""Selected-scope institution inventory is derived from directory evidence."""
from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
import json
import os
from unittest.mock import patch
import unittest

from test_ingestion_directory_two_page import TwoPageAssertions
from test_ingestion_directory import DirectoryConsumerAssertions
from test_ingestion_authority import AuthorityAssertions
import test_ingestion_contracts as contracts


class InventoryLedgerAssertions:
    prepare_two_page = TwoPageAssertions.prepare_two_page
    prepare_directory_handoff = DirectoryConsumerAssertions.prepare_directory_handoff
    ready_directory = DirectoryConsumerAssertions.ready_directory
    prepare = AuthorityAssertions.prepare
    scan_two_page = TwoPageAssertions.scan_two_page

    def test_unprocessed_institutions_remain_in_scoped_ledger(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        job, pages = self.prepare_two_page()
        root = pages[self.parent['url']]
        card = root[root.index(b'<article'):root.index(b'</article>') + len(b'</article>')]
        second = card.replace(b'Instituto de Pesquisa', b'Instituto Novo').replace(b'native-42', b'native-43').replace(b'/journal/court', b'/journal/second')
        third = card.replace(b'Instituto de Pesquisa', b'Instituto Tres').replace(b'native-42', b'native-44').replace(b'/journal/court', b'/journal/third')
        pages[self.parent['url']] = root.replace(b'</main>', second + third + b'</main>')
        self.scan_two_page(job, pages)
        preferences = {'configured': True, 'scopes': ['state'], 'branches': ['executive'],
                       'states': [{'code': 'AA', 'cities': []}]}
        receipt = account_inventory_ledger(self.repo, preferences)
        self.assertEqual(receipt['observed_institutions'], 3)
        self.assertIsNone(receipt['expected_institutions'])
        self.assertEqual(receipt['counts']['missing_institution'], 2)
        other = {**preferences, 'states': [{'code': 'BB', 'cities': []}]}
        self.assertEqual(account_inventory_ledger(self.repo, other)['observed_institutions'], 0)


    def scope(self, state='AA', branch='executive'):
        return {'configured': True, 'scopes': ['state'], 'branches': [branch],
                'states': [{'code': state, 'cities': []}]}

    def three_institution_pages(self):
        job, pages = self.prepare_two_page()
        root = pages[self.parent['url']]
        card = root[root.index(b'<article'):root.index(b'</article>') + len(b'</article>')]
        second = card.replace(b'Instituto de Pesquisa', b'Instituto Novo').replace(b'native-42', b'native-43').replace(b'/journal/court', b'/journal/second')
        third = card.replace(b'Instituto de Pesquisa', b'Instituto Tres').replace(b'native-42', b'native-44').replace(b'/journal/court', b'/journal/third')
        pages[self.parent['url']] = root.replace(b'</main>', second + third + b'</main>')
        pages['https://publisher.example.org/journal/second'] = (b'<section class="institution"><h1>Instituto Novo</h1>'
            b'<a href="https://second.example.org/">Site institucional</a></section>')
        return job, pages

    def approve_and_enable_reader(self):
        from app.ingestion_candidate_jobs import admit_candidate
        from app.ingestion_registry import validate_reader_result
        from app.ingestion_storage import transaction
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            rows = db.execute('SELECT payload FROM ingestion_directory_decisions').fetchall()
        candidate_ids = [json.loads(row['payload'])['candidate_id'] for row in rows]
        candidate = self.registry.get(candidate_ids[-1])
        definition = {**self.parent['definition'], 'id': 'reader-' + candidate['id'], 'url': candidate['url'],
                      'label': candidate['label'], 'role': 'institution'}
        definition.pop('registry_id', None)
        definition.pop('path_prefix', None)
        candidate['definition'] = definition
        self.registry.revise(candidate, candidate['revision'], 'fixture reader')
        candidate = self.registry.get(candidate['id'])
        with transaction(self.repo) as db:
            validate_reader_result(db, candidate, {'status': 'sample_validated', 'enumeration_verified': True})
        return candidate['id']

    def test_three_observed_two_ready_and_one_missing(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        job, pages = self.three_institution_pages()
        self.scan_two_page(job, pages)
        self.approve_and_enable_reader()
        self.scan_two_page(job, pages)
        self.approve_and_enable_reader()
        receipt = account_inventory_ledger(self.repo, self.scope())
        self.assertEqual(receipt['observed_institutions'], 3)
        self.assertEqual(receipt['counts']['incomplete_enumeration'], 2)
        self.assertEqual(receipt['counts']['missing_institution'], 1)
        self.assertIsNone(receipt['expected_institutions'])
        self.assertEqual(len(receipt['directories'][0]['sha256']), 64)
        self.assertEqual(receipt['directories'][0]['source_url'], self.parent['url'])
        self.assertTrue(receipt['directories'][0]['publisher_revision'])
        self.assertTrue(receipt['directories'][0]['reader_revision'])
        self.assertFalse(receipt['national_coverage_verified'])

    def test_failed_partition_and_other_scope_remain_unknown(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        from app.source_discovery import discover_target
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        with patch('app.ingestion_directory_two_page.fetch', side_effect=OSError('network failed')):
            result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'blocked')
        receipt = account_inventory_ledger(self.repo, self.scope())
        self.assertEqual(receipt['directories'][0]['status'], 'blocked')
        self.assertIsNone(receipt['expected_institutions'])
        self.assertEqual(receipt['observed_institutions'], 0)
        self.assertEqual(account_inventory_ledger(self.repo, self.scope('BB'))['directories'], [])
        self.assertEqual(account_inventory_ledger(self.repo, self.scope(branch='judiciary'))['directories'], [])

    def test_duplicate_verified_institution_across_directories_counts_once(self):
        from app.ingestion_inventory_ledger import _receipt
        item = {'name': 'Example', 'candidate_id': 'verified-source', 'target_id': 'directory-one',
                'record_key': 'a', 'state': 'missing_reader', 'identity_verified': True}
        duplicate = {**item, 'target_id': 'directory-two', 'record_key': 'b'}
        result = _receipt([], [item, duplicate], False)
        self.assertEqual(result['observed_institutions'], 1)
        self.assertEqual(result['counts']['missing_reader'], 1)
        # Names and source-local identifiers alone do not prove unrelated rows equal.
        first = {**item, 'candidate_id': None, 'identity_verified': False}
        second = {**duplicate, 'candidate_id': None, 'identity_verified': False}
        self.assertEqual(_receipt([], [first, second], False)['observed_institutions'], 2)
        unverified_first = {**item, 'identity_verified': False}
        unverified_second = {**duplicate, 'identity_verified': False}
        self.assertEqual(_receipt([], [unverified_first, unverified_second], False)['observed_institutions'], 2)

    def test_configured_statewide_directory_is_visible_for_selected_city(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        job, pages = self.prepare_two_page()
        with self.repo.connection() as db:
            target = json.loads(db.execute("SELECT payload FROM discovery_targets WHERE id='directory:typed'").fetchone()['payload'])
            policy = json.loads(db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()['payload'])
            target.update(jurisdiction='municipal', municipality_id=None)
            policy['official_directories'][0].update(jurisdiction='municipal', branch='executive', branch_markers={'legislative': 'camaras'})
            db.execute("UPDATE discovery_targets SET payload=? WHERE id='directory:typed'", (json.dumps(target),))
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
        scope = {'configured': True, 'scopes': ['municipal'], 'branches': ['legislative'],
                 'states': [{'code': 'AA', 'cities': [{'id': '1100001'}]}]}
        receipt = account_inventory_ledger(self.repo, scope)
        self.assertEqual(len(receipt['directories']), 1)
        self.assertEqual(receipt['observed_institutions'], 0)
        unrelated = {**scope, 'states': [{'code': 'BB', 'cities': [{'id': '2200001'}]}]}
        self.assertEqual(account_inventory_ledger(self.repo, unrelated)['directories'], [])

    def test_changed_directory_policy_marks_snapshot_stale(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        with self.repo.connection() as db:
            policy = json.loads(db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()['payload'])
            policy['official_directories'][0]['detail_reader']['website_label'] = 'Changed label'
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
        receipt = account_inventory_ledger(self.repo, self.scope())
        self.assertFalse(receipt['directories'][0]['evidence_current'])
        self.assertEqual(receipt['observed_institutions'], 0)

    def test_ambiguous_directory_configuration_is_not_current(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        with self.repo.connection() as db:
            policy = json.loads(db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()['payload'])
            policy['official_directories'].append(dict(policy['official_directories'][0]))
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
        receipt = account_inventory_ledger(self.repo, self.scope())
        self.assertFalse(receipt['directories'][0]['evidence_current'])
        self.assertEqual(receipt['observed_institutions'], 0)

    def test_configured_directory_without_target_is_reported(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        job, pages = self.prepare_two_page()
        with self.repo.connection() as db:
            policy = json.loads(db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()['payload'])
            policy['official_directories'].append({**policy['official_directories'][0], 'id': 'another-partition'})
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
        receipt = account_inventory_ledger(self.repo, self.scope())
        missing = [item for item in receipt['directories'] if item['directory_id'] == 'another-partition']
        self.assertEqual(missing[0]['status'], 'missing_target')
        self.assertIsNone(receipt['expected_institutions'])

    def test_one_page_typed_directory_records_appear_in_ledger(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        from app.ingestion_listing import enumerate_listing
        from app.source_discovery import discover_target
        self.ready_directory()
        job = self.prepare_directory_handoff()
        discover_target(self.repo, 'directory:typed', job)
        body = json.dumps({'items': [{'id': 'one-page-row', 'title': 'Institution One',
            'institution': 'Institution One', 'institution_id': 'native-one',
            'url': 'https://one.example.org/', 'jurisdiction': 'state', 'branch': 'executive',
            'state': 'AA', 'municipality_id': None, 'publisher_role': 'institution'}], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(enumerate_listing(self.repo, self.queue.claim(['ingestion_listing'])).outcome, 'idle')
        result = account_inventory_ledger(self.repo, self.scope())
        self.assertEqual(result['observed_institutions'], 1)
        self.assertEqual(result['counts']['pending_authority'], 1)
        self.assertEqual(len(result['institutions'][0]['sha256']), 64)
        self.assertIsNone(result['expected_institutions'])

    def test_two_directory_targets_share_one_approved_institution(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        from app.ingestion_listing import enumerate_listing
        from app.ingestion_candidate_jobs import admit_candidate
        from app.source_discovery import discover_target
        self.ready_directory()
        job = self.prepare_directory_handoff()
        discover_target(self.repo, 'directory:typed', job)
        body = json.dumps({'items': [{'id': 'same-row', 'title': 'Institution One',
            'institution': 'Institution One', 'institution_id': 'native-one',
            'url': 'https://one.example.org/', 'jurisdiction': 'state', 'branch': 'executive',
            'state': 'AA', 'municipality_id': None, 'publisher_role': 'institution'}], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(enumerate_listing(self.repo, self.queue.claim(['ingestion_listing'])).outcome, 'idle')
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            policy = json.loads(db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()['payload'])
            duplicate = {**policy['official_directories'][0], 'id': 'duplicate-directory'}
            policy['official_directories'].append(duplicate)
            target = json.loads(db.execute("SELECT payload FROM discovery_targets WHERE id='directory:typed'").fetchone()['payload'])
            target['directory_id'] = duplicate['id']
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
            db.execute("INSERT INTO discovery_targets(id,payload,status) VALUES ('directory:duplicate',?,'unresolved')", (json.dumps(target),))
        self.queue.enqueue('official_directory', 'official-directory:duplicate', {'target_id': 'directory:duplicate'})
        duplicate_job = self.queue.claim(['official_directory'])
        # The first fixture's lease is still running; the next queued job belongs to the duplicate.
        self.assertEqual(duplicate_job['payload']['target_id'], 'directory:duplicate')
        discover_target(self.repo, 'directory:duplicate', duplicate_job)
        result = account_inventory_ledger(self.repo, self.scope())
        self.assertEqual(len(result['directories']), 2)
        self.assertEqual(result['observed_institutions'], 1)
        self.assertEqual(result['counts']['missing_reader'], 1)
        self.assertEqual(len(result['institutions'][0]['directory_evidence']), 2)
        self.assertTrue(result['institutions'][0]['deduplication_key'].startswith('publisher:'))

    def test_status_api_exposes_account_scoped_ledger(self):
        from app.research_workflow import research_status
        from platform_fixtures import configure_owner
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        owner = configure_owner(self.repo, self.parent['definition'])
        status = research_status(self.repo, owner)
        from app import main
        from starlette.requests import Request
        token = self.repo.login('fixture-owner', 'fixture-password')
        request = Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})
        with patch.object(main, 'REPO', self.repo):
            self.assertEqual(main.account_research_status(request)['inventory_ledger'], status['inventory_ledger'])
        self.assertEqual(status['inventory_ledger']['observed_institutions'], 1)
        self.assertIsNone(status['inventory_ledger']['expected_institutions'])
        preferences = self.repo.get_region_preferences(owner)
        self.repo.set_region_preferences(owner, {**preferences,
            'states': [{'code': 'BB', 'name': 'Another state', 'cities': []}]})
        self.assertEqual(research_status(self.repo, owner)['inventory_ledger']['observed_institutions'], 0)

    def test_pending_authority_and_missing_reader_are_distinct(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        from app.ingestion_candidate_jobs import admit_candidate
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        result = account_inventory_ledger(self.repo, self.scope())
        self.assertEqual(result['counts']['pending_authority'], 1)
        self.assertEqual(result['institutions'][0]['publisher_roles']['institution'], 'pending')
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        result = account_inventory_ledger(self.repo, self.scope())
        self.assertEqual(result['counts']['missing_reader'], 1)
        self.assertEqual(result['institutions'][0]['publisher_roles']['institution'], 'verified')
        self.assertEqual(result['institutions'][0]['publisher_roles']['gazette'], 'unknown')
        self.assertEqual(result['institutions'][0]['publisher_roles']['organizer'], 'unknown')

    def test_pagination_is_recorded_as_incomplete(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        job, pages = self.prepare_two_page()
        pages[self.parent['url']] = pages[self.parent['url']].replace(
            b'</main>', b'<a rel="next" href="/journal/page2">Next</a></main>')
        self.scan_two_page(job, pages)
        result = account_inventory_ledger(self.repo, self.scope())
        self.assertEqual(result['directories'][0]['next_page_url'], 'https://publisher.example.org/journal/page2')
        self.assertFalse(result['directories'][0]['enumeration_complete'])
        self.assertIsNone(result['expected_institutions'])

    def test_large_receipt_reports_that_the_item_limit_was_reached(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger, MAX_INSTITUTIONS
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        with self.repo.connection() as db:
            result = json.loads(db.execute("SELECT result FROM discovery_targets WHERE id='directory:typed'").fetchone()['result'])
            row = result['observed_institutions'][0]
            result['observed_institutions'] = [{**row, 'record_key': 'fixture-' + str(i),
                'institution_id': 'native-' + str(i), 'scope': {**row['scope'], 'institution_id': 'native-' + str(i)}}
                for i in range(MAX_INSTITUTIONS + 1)]
            db.execute("UPDATE discovery_targets SET result=? WHERE id='directory:typed'", (json.dumps(result),))
        receipt = account_inventory_ledger(self.repo, self.scope())
        self.assertEqual(len(receipt['institutions']), MAX_INSTITUTIONS)
        self.assertTrue(receipt['institutions_truncated'])
        self.assertIsNone(receipt['directories'][0]['pending_detail_count'])
        self.assertIsNone(receipt['expected_institutions'])

    def test_conflicting_row_cannot_reuse_another_institutions_approval(self):
        from app.ingestion_candidate_jobs import admit_candidate
        from app.ingestion_inventory_ledger import account_inventory_ledger
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            result = json.loads(db.execute("SELECT result FROM discovery_targets WHERE id='directory:typed'").fetchone()['result'])
            existing = result['observed_institutions'][0]
            conflict = {**existing, 'institution_id': 'other-id', 'name': 'Other institution',
                        'scope': {**existing['scope'], 'institution_id': 'other-id'}}
            result['observed_institutions'].append(conflict)
            db.execute("UPDATE discovery_targets SET result=? WHERE id='directory:typed'", (json.dumps(result),))
        receipt = account_inventory_ledger(self.repo, self.scope())
        self.assertEqual(receipt['observed_institutions'], 2)
        self.assertEqual(receipt['counts']['missing_institution'], 1)
        self.assertEqual(receipt['counts']['missing_reader'], 1)

    def test_receipt_removes_url_query_and_fragment(self):
        from app.ingestion_inventory_ledger import _display_url
        self.assertEqual(_display_url('https://official.example.org/path?token=secret#fragment'),
                         'https://official.example.org/path')
        self.assertIsNone(_display_url(None))

    def test_parent_revocation_does_not_report_stale_observations_as_current(self):
        from app.ingestion_inventory_ledger import account_inventory_ledger
        job, pages = self.prepare_two_page()
        self.scan_two_page(job, pages)
        parent = self.registry.get(self.parent['id'])
        parent['authority_status'] = 'rejected'
        self.registry.revise(parent, parent['revision'], 'revoked')
        result = account_inventory_ledger(self.repo, self.scope())
        self.assertFalse(result['directories'][0]['evidence_current'])
        self.assertEqual(result['observed_institutions'], 0)
        self.assertIsNone(result['expected_institutions'])


class InventoryLedgerSqliteTest(InventoryLedgerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class InventoryLedgerPostgresTest(InventoryLedgerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
