import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_authority import authority_current
from app.ingestion_candidate_jobs import admit_candidate
from app.ingestion_registry import bind_observed_channel, validate_reader_result
from app.ingestion_routes import capture_routes, set_route
from app.ingestion_storage import transaction
from app.worker import process_job
from test_ingestion_authority import AuthorityAssertions
import test_ingestion_contracts as contracts


class DirectoryConsumerAssertions:
    def prepare_directory_handoff(self, directory_changes=None, target_changes=None):
        directory = {'id': 'typed-fixture', 'url': self.parent['url'], 'jurisdiction': 'state', 'state': 'AA',
            'branch': 'executive', 'entry_tag': 'h3', 'exclude_labels': '^$', 'host_suffixes': ['.org'],
            'typed_channel': {'registry_id': self.parent['id'], 'source_id': 'directory-records'}}
        directory.update(directory_changes or {})
        target = {'kind': 'directory', 'directory_id': directory['id'], 'jurisdiction': 'state',
                  'state': 'AA', 'branch': 'executive', 'municipality_id': None}
        target.update(target_changes or {})
        policy = {'official_directories': [directory], 'review_retry_seconds': 3600, 'failure_retry_seconds': 60,
                  'request_timeout_seconds': 5, 'max_pages': 1}
        with self.repo.connection() as db:
            db.execute("INSERT INTO reference_datasets VALUES ('discovery_policy.json',?,'fixture') ON CONFLICT(name) DO UPDATE SET payload=excluded.payload", (json.dumps(policy),))
            db.execute("INSERT INTO discovery_targets(id,payload,status) VALUES ('directory:typed',?,'unresolved')", (json.dumps(target),))
        self.queue.enqueue('official_directory', 'official-directory:typed', {'target_id': 'directory:typed'})
        return self.queue.claim(['official_directory'])

    def test_official_directory_job_hands_off_to_verified_typed_reader_without_model(self):
        import hashlib
        import time
        from app.dispatcher import dispatch_discovery
        from app.ingestion_listing import enumerate_listing
        from app.source_discovery import discover_target
        self.ready_directory({'url': 'https://new-institution.example.org/', 'institution_id': 'new-native'})
        job = self.prepare_directory_handoff()
        with patch('app.institution_inventory.fetch', side_effect=AssertionError('Legacy scanner must not run')), \
                patch('app.source_agent.urlopen', side_effect=AssertionError('Model must not run')):
            result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'requested')
        self.assertEqual(self.queue.get('listing:directory-records:current')['state'], 'queued')
        body = json.dumps({'items': [{'id': 'fresh-directory-row', 'title': 'Instituto de Pesquisa',
            'institution': 'Instituto de Pesquisa', 'institution_id': 'new-native',
            'url': 'https://new-institution.example.org/', 'jurisdiction': 'state', 'branch': 'executive',
            'state': 'AA', 'municipality_id': None, 'publisher_role': 'institution'}], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body), \
                patch('app.source_agent.urlopen', side_effect=AssertionError('Model must not run')):
            self.assertEqual(enumerate_listing(self.repo, self.queue.claim(['ingestion_listing'])).outcome, 'idle')
            self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        candidate = self.registry.get(self.decision()['candidate_id'])
        self.assertEqual(candidate['url'], 'https://new-institution.example.org/')
        self.assertTrue(authority_current(self.repo, candidate['id']))
        proof = candidate['authority_evidence']
        self.assertEqual(proof['record_source_id'], 'directory-records')
        self.assertNotEqual(proof['record_key'], self.record['record_key'])
        self.assertEqual(proof['parent_revision'], self.parent['revision'])
        self.assertEqual(proof['receipt']['sha256'], hashlib.sha256(body).hexdigest())
        self.assertEqual(proof['scope']['institution_id'], 'new-native')
        with patch('app.source_agent.urlopen', side_effect=AssertionError('Model must not run')):
            dispatch_discovery(self.repo, self.queue, int(time.time()))
        self.assertIsNotNone(self.queue.get('source_validation:' + candidate['id']))
        with patch('app.institution_inventory.fetch', side_effect=AssertionError('Legacy scanner must not run')):
            repeated = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(repeated['handoff_state'], 'requested')
        with self.repo.connection() as db:
            rows = db.execute('SELECT id FROM registry_sources WHERE url=?', ('https://new-institution.example.org/',)).fetchall()
        self.assertEqual([row['id'] for row in rows], [candidate['id']])

    def test_handoff_rejects_invented_directory_and_wrong_scope(self):
        from app.source_discovery import discover_target
        self.ready_directory()
        job = self.prepare_directory_handoff({'url': 'https://invented.example.org/'})
        with patch('app.institution_inventory.fetch', side_effect=AssertionError('Do not fall back')):
            result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'blocked')
        self.assertIn('identity or scope', result['reason'])
        self.assertIsNone(self.queue.get('listing:directory-records:current'))
        with self.repo.connection() as db:
            row = db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()
            policy = json.loads(row['payload'])
            policy['official_directories'][0]['url'] = self.parent['url']
            policy['official_directories'][0]['state'] = 'BB'
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='discovery_policy.json'", (json.dumps(policy),))
        result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'blocked')
        self.assertIn('target scope', result['reason'])
        self.assertIsNone(self.queue.get('listing:directory-records:current'))

    def test_handoff_revoked_parent_never_schedules_listing(self):
        from app.source_discovery import discover_target
        self.ready_directory()
        job = self.prepare_directory_handoff()
        parent = self.registry.get(self.parent['id'])
        parent['authority_status'] = 'rejected'
        self.registry.revise(parent, parent['revision'], 'revoked')
        result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'blocked')
        self.assertIsNone(self.queue.get('listing:directory-records:current'))

    def test_handoff_stale_lease_does_not_commit_listing(self):
        from app.source_discovery import discover_target
        from app.job_queue import LeaseLost
        self.ready_directory()
        job = self.prepare_directory_handoff()
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        with self.assertRaises(LeaseLost):
            discover_target(self.repo, 'directory:typed', job)
        self.assertIsNone(self.queue.get('listing:directory-records:current'))

    def test_handoff_rejects_an_unrelated_activated_channel(self):
        from app.source_discovery import discover_target
        self.ready_directory()
        job = self.prepare_directory_handoff({'typed_channel': {'registry_id': self.parent['id'], 'source_id': 'source'}})
        result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'blocked')
        self.assertIn('reader channel', result['reason'])
        self.assertIsNone(self.queue.get('listing:source:current'))

    def test_handoff_requires_a_validated_enumeration_reader(self):
        from app.source_discovery import discover_target
        self.ready_directory()
        job = self.prepare_directory_handoff()
        with transaction(self.repo) as db:
            validate_reader_result(db, self.parent, {'status': 'blocked'})
        result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'blocked')
        self.assertIn('verified enumeration reader', result['reason'])
        self.assertIsNone(self.queue.get('listing:directory-records:current'))

    def test_handoff_requires_matching_job_and_active_route(self):
        from app.source_discovery import discover_target
        self.ready_directory()
        job = self.prepare_directory_handoff()
        with self.assertRaisesRegex(ValueError, 'own discovery lease'):
            discover_target(self.repo, 'directory:typed', {**job, 'payload': {'target_id': 'different'}})
        set_route(self.repo, 'source:directory-records', 'paused', 1, {'reason': 'test pause'})
        result = discover_target(self.repo, 'directory:typed', job)
        self.assertEqual(result['handoff_state'], 'blocked')
        self.assertIsNone(self.queue.get('listing:directory-records:current'))

    def test_handoff_configuration_rejects_ambiguous_channel_mapping(self):
        from app.bootstrap_discovery import _validate_directories
        base = {'id': 'fixture', 'url': 'https://directory.gov.br/', 'jurisdiction': 'federal',
                'branch': 'executive', 'entry_tag': 'h3', 'exclude_labels': '^$', 'host_suffixes': ['.gov.br']}
        _validate_directories([{**base, 'typed_channel': {'registry_id': 'registry', 'source_id': 'source'}}])
        for value in ({}, {'registry_id': 'registry'}, {'registry_id': 'registry', 'source_id': ''},
                      {'registry_id': 'registry', 'source_id': 'source', 'other': 'unexpected'}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _validate_directories([{**base, 'typed_channel': value}])

    def ready_directory(self, changes=None):
        AuthorityAssertions.prepare(self, changes)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.parent, {'status': 'sample_validated', 'enumeration_verified': True})
            bind_observed_channel(db, 'directory-records', {**self.parent['definition'], 'registry_id': self.parent['id']})
        set_route(self.repo, 'source:directory-records', 'v2', 0, {'reason': 'isolated typed directory'})

    def directory_job(self):
        with transaction(self.repo) as db:
            fence = capture_routes(db, ['shared-resources', 'source:directory-records'], 'v2')
            payload = {'source_id': 'directory-records', 'record_key': self.record['record_key'],
                       'record_revision': 1, '_ingestion_fence': fence}
            self.queue.enqueue('ingestion_admission', 'directory-record:' + self.record['record_key'], payload, transaction=db)
        return self.queue.claim(['ingestion_admission'])

    def decision(self):
        with self.repo.connection() as db:
            return json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])

    def enumerate_directory(self, body, refresh_token=None):
        from app.ingestion_dispatch import dispatch_source
        from app.ingestion_listing import enumerate_listing
        definition = {**self.parent['definition'], 'registry_id': self.parent['id']}
        self.assertEqual(len(dispatch_source(self.repo, 'directory-records', definition, refresh_token)), 1)
        with patch('collectors.sources.fetch', return_value=body) as transport:
            self.assertEqual(enumerate_listing(self.repo, self.queue.claim(['ingestion_listing'])).outcome, 'idle')
        self.assertEqual(transport.call_count, 1)
        return definition

    def test_directory_admission_approves_an_existing_institution_without_making_a_concurso(self):
        self.ready_directory()
        with patch('urllib.request.urlopen', side_effect=AssertionError('No model or network is needed for archived directory proof')):
            result = admit_candidate(self.repo, self.directory_job())
        self.assertEqual(result.outcome, 'directory_approved')
        self.assertEqual(self.decision()['candidate_id'], 'child')
        self.assertTrue(authority_current(self.repo, 'child'))
        with self.repo.connection() as db:
            self.assertIsNone(db.execute("SELECT workspace_id FROM discovery_records WHERE source_id='directory-records'").fetchone()[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)

    def test_unknown_institution_is_registered_and_replay_keeps_its_revision(self):
        self.ready_directory({'url': 'https://new-institution.example.org/', 'institution_id': 'another-native-id'})
        self.assertEqual(admit_candidate(self.repo, self.directory_job()).outcome, 'directory_approved')
        identity = self.decision()['candidate_id']
        self.assertNotEqual(identity, 'child')
        source = self.registry.get(identity)
        self.assertEqual(source['url'], self.record['url'])
        self.assertEqual(source['reader']['state'], 'unconfigured')
        with self.repo.connection() as db:
            self.assertIsNotNone(db.execute('SELECT source_id FROM source_validation_tasks WHERE source_id=?', (identity,)).fetchone())
        self.assertEqual(admit_candidate(self.repo, self.directory_job()).outcome, 'directory_approved')
        self.assertEqual(self.registry.get(identity)['revision'], source['revision'])

    def test_real_listing_dispatch_discovers_the_institution_without_a_historical_directory_sweep(self):
        from collectors.archive import read_public_archive
        from collectors.sources import LIMIT
        from app.ingestion_dispatch import dispatch_source
        self.ready_directory({'url': 'https://new-institution.example.org/'})
        receipt = self.record['listing_evidence']
        _, body = read_public_archive(receipt['archive_key'], receipt['sha256'], LIMIT)
        definition = self.enumerate_directory(body)
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        self.assertEqual(dispatch_source(self.repo, 'directory-records', definition), [])
        with self.repo.connection() as db:
            lanes = [row['lane'] for row in db.execute('SELECT lane FROM ingestion_listing_requests').fetchall()]
            self.assertEqual(lanes, ['current'])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 0)
            coverage = json.loads(db.execute('SELECT payload FROM ingestion_coverage').fetchone()[0])
            self.assertEqual(coverage['inventory_kind'], 'institution_directory')

    def test_missing_website_does_not_block_later_rows_and_a_repaired_native_record_recovers(self):
        from datetime import datetime, timezone
        self.ready_directory()
        missing = {'id': 'missing-site', 'title': 'Missing website', 'institution': 'Missing website',
            'institution_id': 'missing-native', 'url': None, 'jurisdiction': 'municipal', 'branch': 'executive',
            'state': 'AA', 'municipality_id': '1100001', 'publisher_role': 'institution'}
        later = {**missing, 'id': 'later', 'title': 'Later institution', 'institution': 'Later institution',
                 'institution_id': 'later-native', 'url': 'https://later-institution.example.org/'}
        self.enumerate_directory(json.dumps({'items': [missing, later], 'end': True}).encode())
        outcomes = [admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome for _ in range(2)]
        self.assertCountEqual(outcomes, ['directory_pending', 'directory_approved'])
        with self.repo.connection() as db:
            records = db.execute("SELECT record_key,payload FROM discovery_records WHERE source_id='directory-records'").fetchall()
            failed = next(row['record_key'] for row in records if json.loads(row['payload']).get('reader_issues'))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM registry_sources WHERE url=?', (self.parent['url'],)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_fetch'").fetchone()[0], 0)
        self.enumerate_directory(json.dumps({'items': [{**missing, 'url': 'https://repaired-institution.example.org/'}, later],
            'end': True}).encode(), datetime.now(timezone.utc).isoformat())
        self.assertEqual(admit_candidate(self.repo, self.queue.claim(['ingestion_admission'])).outcome, 'directory_approved')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT revision FROM discovery_records WHERE record_key=?', (failed,)).fetchone()[0], 2)
            current = db.execute('''SELECT decision.payload FROM ingestion_directory_decisions decision
                JOIN discovery_records record ON record.source_id=decision.source_id AND record.record_key=decision.record_key
                AND record.revision=decision.record_revision''').fetchall()
            self.assertEqual([json.loads(row['payload'])['state'] for row in current], ['approved', 'approved'])

    def test_incomplete_scope_and_wrong_publisher_role_stay_explicit_without_fetching(self):
        self.ready_directory({'institution_id': None})
        self.assertEqual(admit_candidate(self.repo, self.directory_job()).outcome, 'directory_pending')
        self.assertEqual(self.decision()['reason'], 'institution_or_scope_evidence_incomplete')
        self.assertEqual(self.registry.get('child')['authority_status'], 'pending')

    def test_directory_relationship_does_not_approve_a_gazette_or_organizer(self):
        self.ready_directory({'publisher_role': 'gazette'})
        self.assertEqual(admit_candidate(self.repo, self.directory_job()).outcome, 'directory_pending')
        self.assertEqual(self.decision()['reason'], 'directory_does_not_prove_publishing_relationship')

    def test_impossible_municipal_judiciary_is_retained_without_inventing_a_source(self):
        self.ready_directory({'jurisdiction': 'municipal', 'branch': 'judiciary', 'municipality_id': '1100001'})
        self.assertEqual(admit_candidate(self.repo, self.directory_job()).outcome, 'directory_pending')
        self.assertEqual(self.decision()['reason'], 'directory_scope_not_applicable')

    def test_unknown_ibge_territory_is_not_added_to_national_inventory(self):
        self.ready_directory({'jurisdiction': 'municipal', 'municipality_id': '9999999'})
        self.assertEqual(admit_candidate(self.repo, self.directory_job()).outcome, 'directory_pending')
        self.assertEqual(self.decision()['reason'], 'directory_territory_unresolved')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM registry_sources').fetchone()[0], 2)

    def test_administrator_rejection_survives_automatic_directory_discovery(self):
        self.ready_directory()
        child = self.registry.get('child')
        child['authority_status'] = 'rejected'
        self.registry.revise(child, child['revision'], 'explicit rejection')
        self.assertEqual(admit_candidate(self.repo, self.directory_job()).outcome, 'directory_rejected')
        self.assertEqual(self.registry.get('child')['authority_status'], 'rejected')

    def test_revoked_directory_cannot_approve_a_queued_child(self):
        self.ready_directory()
        job = self.directory_job()
        parent = self.registry.get(self.parent['id'])
        parent['authority_status'] = 'rejected'
        self.registry.revise(parent, parent['revision'], 'revoke directory')
        self.assertEqual(process_job(self.repo, self.queue, job, '/tmp/unused-directory-snapshot'), 'superseded')
        self.assertEqual(self.registry.get('child')['authority_status'], 'pending')


class DirectoryConsumerSqliteTest(DirectoryConsumerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class DirectoryConsumerPostgresTest(DirectoryConsumerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
