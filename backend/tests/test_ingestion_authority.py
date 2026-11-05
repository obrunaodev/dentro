import hashlib
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from unittest.mock import patch

from app.ingestion_authority import approve_directory_record, authority_current, qualified_definition, publisher_scope
from app.ingestion_discovery import retain_record
from app.ingestion_storage import transaction
from app.source_registry import SourceRegistry
from collectors.protocols import parse_json
from collectors.registry import validate_source
from collectors.sources import archive_response
from platform_fixtures import seed_registry
import test_ingestion_contracts as contracts


class AuthorityAssertions:
    def prepare(self, changes=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder.name + '/archive'})
        env.start()
        self.addCleanup(env.stop)
        entry = seed_registry(self.repo, folder.name)
        self.registry = SourceRegistry(self.repo)
        parent = self.registry.get(entry['id'])
        config = {'items_path': 'items', 'record_mapping': {'id_path': 'id', 'kind': 'unresolved', 'end_path': 'end'},
            'authority_directory': True, 'fields': {name: name for name in ('title', 'url', 'institution', 'institution_id',
                'jurisdiction', 'branch', 'state', 'municipality_id', 'publisher_role')}}
        parent.update(kind='institution', authority_status='approved',
                      authority_review={'reviewer_id': 1, 'evidence_url': parent['url']})
        parent['definition'] = {**parent['definition'], 'adapter': 'json', 'role': 'institution', 'config': config}
        parent['definition']['path_prefix'] = '/journal'
        parent['authority_review'].update(verified_namespace=parent['url'], verified_scope=publisher_scope(parent))
        self.registry.revise(parent, parent['revision'], 'approved directory fixture')
        self.parent = self.registry.get(parent['id'])
        self.registry.discover({**entry, 'id': 'child', 'kind': 'institution', 'url': 'https://institution.example.org/', 'definition': None})
        row = {'id': 'native-row-17', 'title': 'Instituto de Pesquisa', 'institution': 'Instituto de Pesquisa',
               'institution_id': 'official-directory-native-91', 'url': 'https://institution.example.org/',
               'jurisdiction': 'state', 'branch': 'executive', 'state': 'AA', 'municipality_id': None, 'publisher_role': 'institution'}
        row.update({} if changes is None else changes)
        body = json.dumps({'items': [row], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('directory_fixture', body, digest)
        records, _ = parse_json(body, validate_source(parent['definition']), parent['url'])
        self.record = {**records[0], 'listing_evidence': {'url': parent['url'], 'sha256': digest, 'archive_key': archive}}
        with transaction(self.repo) as db:
            retain_record(db, 'directory-records', self.record)

    def approve(self):
        with patch('urllib.request.urlopen', side_effect=AssertionError('Authority verification must not call a model')):
            return approve_directory_record(self.repo, 'child', self.registry.get('child')['revision'],
                self.parent['id'], 'directory-records', self.record['record_key'], 'directory-verifier')

    def test_archived_explicit_identity_and_scope_approve_without_model(self):
        self.prepare()
        self.assertEqual(self.approve()['state'], 'approved')
        child = self.registry.get('child')
        self.assertEqual(child['reader']['state'], 'unconfigured')
        self.assertTrue(authority_current(self.repo, 'child'))
        self.assertEqual(child['authority_evidence']['literal_link'], child['url'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_organizations').fetchone()[0], 1)

    def test_a_gazette_and_institution_at_one_url_keep_their_roles(self):
        self.prepare()
        institution = self.registry.get('child')
        journal = {**institution, 'id': 'same-site-gazette', 'kind': 'gazette'}
        self.assertTrue(self.registry.discover(journal))
        self.assertEqual(self.registry.identity_for(institution), 'child')
        self.assertEqual(self.registry.identity_for(journal), 'same-site-gazette')

    def test_seeded_parent_is_not_automatic_approval(self):
        self.prepare()
        parent = self.registry.get(self.parent['id'])
        parent.update(authority_status='seeded')
        self.registry.revise(parent, parent['revision'], 'unverified seed')
        self.assertEqual(self.approve()['state'], 'pending')

    def test_scope_mismatch_and_missing_identity_stay_pending(self):
        self.prepare({'institution_id': None, 'branch': 'judiciary'})
        self.assertEqual(self.approve()['reason'], 'institution_or_scope_evidence_incomplete')
        self.assertEqual(self.registry.get('child')['authority_status'], 'pending')

    def test_a_native_id_without_an_explicit_institution_name_stays_pending(self):
        self.prepare({'institution': None})
        self.assertEqual(self.approve()['reason'], 'institution_or_scope_evidence_incomplete')

    def test_directory_cannot_establish_a_gazette_relationship(self):
        self.prepare({'publisher_role': 'gazette'})
        self.assertEqual(self.approve()['reason'], 'directory_relationship_or_scope_mismatch')

    def test_revoked_parent_invalidates_acquisition_authority(self):
        self.prepare()
        self.approve()
        parent = self.registry.get(self.parent['id'])
        parent['authority_status'] = 'rejected'
        self.registry.revise(parent, parent['revision'], 'revoked directory')
        self.assertFalse(authority_current(self.repo, 'child'))

    def test_reader_revision_does_not_revoke_unchanged_directory_authority(self):
        self.prepare()
        self.approve()
        parent = self.registry.get(self.parent['id'])
        parent['definition']['config']['acquisition_terms'] = ['concurso público']
        self.registry.revise(parent, parent['revision'], 'reader recipe changed')
        self.assertTrue(authority_current(self.repo, 'child'))

    def test_rejection_is_not_automatically_overwritten(self):
        self.prepare()
        child = self.registry.get('child')
        child['authority_status'] = 'rejected'
        self.registry.revise(child, child['revision'], 'administrator rejection')
        self.assertEqual(self.approve()['state'], 'rejected')

    def test_modified_record_or_archive_cannot_approve(self):
        self.prepare()
        key = self.record['listing_evidence']['archive_key']
        (Path(os.environ['DENTRO_SOURCE_ARCHIVE']) / key).write_bytes(b'{"faked":true}')
        with self.assertRaisesRegex(ValueError, 'integrity'):
            self.approve()
        self.assertEqual(self.registry.get('child')['authority_status'], 'pending')

    def test_reader_cannot_broaden_a_verified_institution_namespace(self):
        self.prepare()
        parent = self.registry.get(self.parent['id'])
        parent['definition']['path_prefix'] = '/'
        with self.assertRaisesRegex(ValueError, 'namespace'):
            qualified_definition(parent)

    def test_changing_a_reviewed_namespace_requires_new_authority_evidence(self):
        self.prepare()
        self.approve()
        parent = self.registry.get(self.parent['id'])
        parent['url'] = 'https://publisher.example.org/another-institution'
        self.registry.revise(parent, parent['revision'], 'changed namespace without approval')
        self.assertFalse(authority_current(self.repo, 'child'))


class IngestionAuthorityTest(AuthorityAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionAuthorityPostgresTest(AuthorityAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_concurrent_new_publisher_paths_create_one_scoped_role(self):
        self.prepare()
        barrier = Barrier(8)
        candidate = {'label': 'Concurrent institution', 'kind': 'institution', 'definition': None,
            'url': 'https://new-institution.example.org/', 'provenance_url': self.parent['url'],
            'jurisdiction': self.parent['jurisdiction'], 'branch': self.parent['branch'], 'geography': self.parent['geography']}
        def discover(index):
            barrier.wait(timeout=10)
            return SourceRegistry(self.repo).discover({**candidate, 'id': 'parallel-' + str(index)})
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(discover, range(8)))
        self.assertEqual(sum(results), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM registry_sources WHERE url=?', (candidate['url'],)).fetchone()[0], 1)

    def test_concurrent_child_approvals_lock_the_shared_authority_chain_without_upgrading(self):
        self.prepare()
        child = self.registry.get('child')
        second = {key: child[key] for key in ('label', 'kind', 'definition', 'provenance_url', 'jurisdiction', 'branch', 'geography')}
        second.update(id='second-child', url='https://second-institution.example.org/')
        self.registry.discover(second)
        raw = {'id': 'second-row', 'title': 'Second institution', 'institution': 'Second institution',
            'institution_id': 'second-native', 'url': second['url'], 'jurisdiction': 'state', 'branch': 'executive',
            'state': 'AA', 'municipality_id': None, 'publisher_role': 'institution'}
        body = json.dumps({'items': [raw], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('directory_fixture', body, digest)
        records, _ = parse_json(body, validate_source(self.parent['definition']), self.parent['url'])
        record = {**records[0], 'listing_evidence': {'url': self.parent['url'], 'sha256': digest, 'archive_key': archive}}
        with transaction(self.repo) as db:
            retain_record(db, 'directory-records', record)
        barrier = Barrier(2)
        def approve(item):
            identity, key = item
            barrier.wait(timeout=10)
            return approve_directory_record(self.repo, identity, 1, self.parent['id'], 'directory-records', key, 'directory-verifier')
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(approve, [('child', self.record['record_key']), ('second-child', record['record_key'])]))
        self.assertEqual([result['state'] for result in results], ['approved', 'approved'])
