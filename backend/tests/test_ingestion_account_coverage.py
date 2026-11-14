"""Account coverage uses actual ingestion evidence instead of legacy zero counters."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import os
import json
import unittest
from unittest.mock import patch

from app.coverage_cache import CollectionCoverageCache
from app.ingestion_account_coverage import account_ingestion_coverage
from test_ingestion_integrated_release import IntegratedReleaseAssertions
from test_ingestion_gazette import edition_pdf
import test_ingestion_contracts as contracts


class AccountCoverageAssertions:
    setUp = IntegratedReleaseAssertions.setUp
    prepare = IntegratedReleaseAssertions.prepare
    record = IntegratedReleaseAssertions.record
    run_job = IntegratedReleaseAssertions.run_job
    select = IntegratedReleaseAssertions.select
    enumerate = IntegratedReleaseAssertions.enumerate
    process_pdfs = IntegratedReleaseAssertions.process_pdfs
    publish = IntegratedReleaseAssertions.publish

    def populated(self):
        source = self.select()
        url = 'https://files.example.org/coverage.pdf'
        self.enumerate(source, [self.record('coverage', '01/2026', document_url=url)])
        self.process_pdfs({url: edition_pdf([['Concurso publico. Instituto de Pesquisa. Edital 01/2026.',
            'Quadro de cargos e vagas.', 'Cargo: Analista de informatica', 'Regime estatutario.', 'Local de trabalho: AA.',
            'As inscricoes para todos os cargos serao realizadas no periodo de 02/11/2026 a 20/11/2026.']])})
        self.publish(source)
        return source

    def test_actual_v2_pipeline_has_resources_while_legacy_document_count_is_zero(self):
        source = self.populated()
        legacy = self.repo.collection_coverage()
        self.assertEqual(sum(row['unique_documents'] for row in legacy['sources']), 0)
        result = account_ingestion_coverage(self.repo, [source])
        self.assertEqual(result['selected_sources'], 1)
        self.assertEqual(result['workspaces']['total'], 1)
        self.assertEqual(result['workspaces']['by_decision'], {'active': 1})
        self.assertEqual(result['resources']['associations'], 1)
        self.assertEqual(result['resources']['distinct_files'], 1)
        self.assertEqual(result['resources']['downloaded_files'], 1)
        self.assertEqual(result['discovery_records']['total'], 1)
        self.assertEqual(result['sources'][0]['reader']['state'], 'enumeration_ready')
        self.assertTrue(result['sources'][0]['last_successful_listing_check'])
        self.assertTrue(result['sources'][0]['coverage'])
        self.assertTrue(result['catalog_publication']['last_published_at'])
        self.assertFalse(result['national_coverage_verified'])

    def test_public_api_and_account_status_expose_same_additive_metrics(self):
        self.populated()
        with patch.object(self.main, 'COVERAGE_CACHE', CollectionCoverageCache()):
            coverage = self.main.collection_coverage(self.request)
        status = self.main.account_research_status(self.request)
        self.assertEqual(coverage['ingestion_v2'], status['ingestion_v2'])
        self.assertIn('Legacy collection tables only', coverage['legacy_metrics']['basis'])
        self.assertEqual(coverage['ingestion_v2']['resources']['distinct_files'], 1)

    def test_dispositions_distinguish_preliminary_excluded_and_unclassified(self):
        source = self.populated()
        with self.repo.connection() as db:
            row = db.execute('SELECT id,payload FROM contest_workspaces').fetchone()
        payload = json.loads(row['payload'])
        for decision in ('preliminary', 'excluded', None):
            if decision is None:
                payload.pop('catalog_decision')
            else:
                payload['catalog_decision']['inclusion'] = decision
            with self.repo.connection() as db:
                db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), row['id']))
            result = account_ingestion_coverage(self.repo, [source])
            self.assertEqual(result['workspaces'], {'total': 1, 'by_decision': {decision or 'unclassified': 1}})

    def test_other_account_and_unselected_region_do_not_receive_existing_metrics(self):
        self.populated()
        empty = account_ingestion_coverage(self.repo, [])
        self.assertEqual(empty['workspaces']['total'], 0)
        self.assertEqual(empty['resources']['downloaded_files'], 0)
        self.assertEqual(empty['discovery_records']['total'], 0)
        self.assertEqual(empty['sources'], [])
        other = self.repo.create_user('coverage-other', 'other-test-password')
        from app.research_workflow import research_status
        self.assertEqual(research_status(self.repo, other)['ingestion_v2']['selected_sources'], 0)

    def test_stale_reader_scope_and_unrequested_windows_never_claim_coverage(self):
        source = self.populated()
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_coverage SET scope_hash='unselected-account-scope'")
        result = account_ingestion_coverage(self.repo, [source])
        self.assertEqual(result['sources'][0]['coverage'], [])
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_channels SET reader_revision=reader_revision+1')
        result = account_ingestion_coverage(self.repo, [source])
        self.assertEqual(result['sources'][0]['reader']['current'], 0)
        self.assertEqual(result['sources'][0]['coverage'], [])
        self.assertFalse(result['national_coverage_verified'])

    def test_idle_queue_and_unconfigured_source_do_not_imply_enumeration(self):
        source = self.select()
        result = account_ingestion_coverage(self.repo, [source])
        self.assertEqual(result['sources'][0]['listing'], [])
        self.assertEqual(result['sources'][0]['coverage'], [])
        self.assertEqual(result['sources'][0]['last_successful_listing_check'], None)
        self.assertEqual(result['resources']['downloaded_files'], 0)
        self.assertIsNone(result['catalog_publication']['last_published_at'])
        self.assertFalse(result['national_coverage_verified'])

    def test_shared_file_is_counted_once_across_two_owned_unit_associations(self):
        source = self.populated()
        with self.repo.connection() as db:
            db.execute('''INSERT INTO contest_resources(id,workspace_id,resource_key,unit_key,
                desired_generation,applied_generation,desired_input,input_fingerprint,state,updated_at)
                SELECT 'another-owned-unit',workspace_id,resource_key,'another-unit',
                    desired_generation,applied_generation,desired_input,input_fingerprint,state,updated_at
                FROM contest_resources LIMIT 1''')
        result = account_ingestion_coverage(self.repo, [source, source])
        self.assertEqual(result['selected_sources'], 1)
        self.assertEqual(result['workspaces']['total'], 1)
        self.assertEqual(result['resources']['associations'], 2)
        self.assertEqual(result['resources']['distinct_files'], 1)
        self.assertEqual(result['resources']['downloaded_files'], 1)

    def test_gazette_totals_do_not_overwrite_workspace_count_or_include_old_reader(self):
        source = self.populated()
        detail = account_ingestion_coverage(self.repo, [source])['sources'][0]
        revision = detail['reader']['revision']
        with self.repo.connection() as db:
            key = db.execute('SELECT resource_key FROM contest_resources').fetchone()[0]
            for index, reader in [('current-1', revision), ('current-2', revision), ('old-reader', revision + 1)]:
                db.execute("INSERT INTO gazette_indexing VALUES (?,?,1,1,?,?,'ready')",
                    (index, key, index, json.dumps({'reader_revision': reader})))
                db.execute("INSERT INTO gazette_index_lanes VALUES (?,?,?,'current','2026-11-04')", (index, source['id'], index))
                db.execute('INSERT INTO gazette_index_pages VALUES (?,1,0)', (index,))
        result = account_ingestion_coverage(self.repo, [source])
        self.assertEqual(result['workspaces']['total'], 1)
        self.assertEqual(result['gazette_indexing'], {'total': 2, 'by_state': {'ready': 2}})
        self.assertEqual(result['sources'][0]['gazette_indexing']['unaccepted_pages'], 1)

    def test_grouped_replay_block_reports_distinct_current_editions(self):
        source = self.populated()
        reader = account_ingestion_coverage(self.repo, [source])['sources'][0]['reader']['revision']
        with self.repo.connection() as db:
            resource = db.execute('SELECT resource_key FROM contest_resources').fetchone()[0]
            for index, revision, state, reason in (
                ('one', reader, 'partial', 'gazette_replay_group_over_limit'),
                ('same-resource', reader, 'partial', 'gazette_replay_group_over_limit'),
                ('legacy-reason', reader, 'partial', 'gazette_replay_multiple_indexes'),
                ('obsolete', reader + 1, 'partial', 'gazette_replay_peer_not_ready'),
                ('finished', reader, 'complete', 'gazette_replay_peer_not_ready'),
            ):
                payload = {'reader_revision': revision, 'waiting_reason': reason}
                db.execute('INSERT INTO gazette_indexing VALUES (?,?,1,1,?,?,?)',
                           (index, resource, index, json.dumps(payload), state))
                db.execute("INSERT INTO gazette_index_lanes VALUES (?,?,?,'current','2026-11-04')",
                           (index, source['id'], index))
        info = account_ingestion_coverage(self.repo, [source])['sources'][0]['gazette_indexing']
        self.assertEqual(info['replay_blocked'], {'gazette_replay_group_over_limit': 1})

    def test_unindexed_edition_requests_remain_visible_per_selected_source(self):
        source = self.populated()
        detail = account_ingestion_coverage(self.repo, [source])['sources'][0]
        revision = detail['reader']['revision']
        with self.repo.connection() as db:
            key = db.execute('SELECT resource_key FROM contest_resources').fetchone()[0]
            record = db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=? LIMIT 1', (source['id'],)).fetchone()
            db.execute('''INSERT INTO ingestion_edition_requests VALUES
                (?,?,?,?,?,?,?, ?,0)''', ('supplement', key, source['id'], record['record_key'], record['revision'],
                'partition', 'current', json.dumps({'reader_revision': revision})))
            db.execute('''INSERT INTO ingestion_edition_requests VALUES
                (?,?,?,?,?,?,?, ?,0)''', ('stale', key, source['id'], record['record_key'], record['revision'],
                'partition', 'current', json.dumps({'reader_revision': revision + 1})))
            db.execute('''INSERT INTO ingestion_edition_requests VALUES
                (?,?,?,?,?,?,?, ?,0)''', ('old-record', key, source['id'], record['record_key'], record['revision'] + 1,
                'partition', 'current', json.dumps({'reader_revision': revision})))
        result = account_ingestion_coverage(self.repo, [source])['sources'][0]['gazette_indexing']
        self.assertEqual(result['awaiting_index'], 1)
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_edition_requests SET applied_raw=1 WHERE id=?', ('supplement',))
        result = account_ingestion_coverage(self.repo, [source])['sources'][0]['gazette_indexing']
        self.assertEqual(result['awaiting_index'], 0)

    def test_501_legacy_sources_skip_detail_queries_and_cannot_claim_v2_counts(self):
        sources = [{'id': 'legacy-' + str(index), 'label': 'Legacy'} for index in range(501)]
        result = account_ingestion_coverage(self.repo, sources)
        self.assertEqual(result['configured_sources'], 501)
        self.assertEqual(result['selected_sources'], 0)
        self.assertEqual(result['sources'], [])

    def test_later_failed_listing_does_not_advance_last_successful_check(self):
        source = self.populated()
        before = account_ingestion_coverage(self.repo, [source])['sources'][0]['last_successful_listing_check']
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_listing_requests SET state='failed',reason='publisher_unavailable',desired_generation=desired_generation+1")
        result = account_ingestion_coverage(self.repo, [source])['sources'][0]
        self.assertEqual(result['last_successful_listing_check'], before)
        self.assertTrue(all(item['state'] == 'failed' for item in result['listing']))


class AccountCoverageSqliteTest(AccountCoverageAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class AccountCoveragePostgresTest(AccountCoverageAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
