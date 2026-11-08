"""Exercise newly populated event lists through the real admission and permission workers."""
import hashlib
import json
import os
import unittest
from copy import deepcopy
from unittest.mock import patch

from app.ingestion_listing import request_listing
from app.ingestion_permissions import require_resource_permission
from app.ingestion_record_context import evidence_context
from app.ingestion_routes import RouteChanged
from app.source_registry import SourceRegistry
from collectors.browser_client import RenderedBody
from collectors.auxiliary_event_records import replay_auxiliary_record
from test_ingestion_auxiliary_heads import fixture_args
from test_ingestion_auxiliary_worker import AuxiliaryWorkerAssertions
import test_ingestion_contracts as contracts

BASE_DOM = ('<html><h2>Concurso público</h2><h3>literal unknown date</h3>'
            '<a href="/docs/opening.pdf">Edital de abertura</a></html>').encode()
EXTRA = {'download': 'answers.pdf', 'display': 'Gabarito definitivo', 'published': '12/12/2026 09:00'}
EXTRA_DOM = ('<h3>12/12/2026 09:00</h3>'
             '<a href="/docs/answers.pdf">Gabarito definitivo</a>').encode()


def automatic_fixture(entry):
    args = fixture_args(entry)
    args[0]['title_binding'] = 'displayed_heading'
    args[3] = RenderedBody(BASE_DOM, {**args[3].browser_evidence, 'sha256': hashlib.sha256(BASE_DOM).hexdigest()})
    return args


class DynamicAssertions:
    setUp = AuxiliaryWorkerAssertions.setUp
    prepare = AuxiliaryWorkerAssertions.prepare
    record = AuxiliaryWorkerAssertions.record
    candidate = AuxiliaryWorkerAssertions.candidate
    run_inspection_fetch = AuxiliaryWorkerAssertions.run_inspection_fetch
    inspected = AuxiliaryWorkerAssertions.inspected
    scan = AuxiliaryWorkerAssertions.scan
    retain = AuxiliaryWorkerAssertions.retain
    job = AuxiliaryWorkerAssertions.job
    institution_link = AuxiliaryWorkerAssertions.institution_link
    acquire = AuxiliaryWorkerAssertions.acquire
    prepare_auxiliary = AuxiliaryWorkerAssertions.prepare_auxiliary
    fetch = AuxiliaryWorkerAssertions.fetch
    run_worker = AuxiliaryWorkerAssertions.run_worker
    change_api = AuxiliaryWorkerAssertions.change_api

    def prepare_automatic(self):
        with patch('test_ingestion_auxiliary_worker.fixture_args', side_effect=automatic_fixture):
            self.prepare_auxiliary()
        self.change_api(newDocuments=[])
        self.definition = {**self.entry['definition'], 'registry_id': self.source}

    def render(self, body):
        self.args[3] = RenderedBody(body, {**self.args[3].browser_evidence,
            'sha256': hashlib.sha256(body).hexdigest(), 'capture': self.args[4]})

    def refresh(self, token=None):
        request_listing(self.repo, self.source, self.definition, refresh_token=token)
        return self.run_worker('ingestion_listing')

    def test_new_list_automatically_joins_same_edition_and_repeats_idempotently(self):
        self.prepare_automatic()
        original_reader = SourceRegistry(self.repo).get(self.source)['reader']['reader_revision']
        self.assertEqual(self.refresh(), 'blocked')
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            row = db.execute('SELECT record_key,revision,workspace_id FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()
            first = dict(row)
            grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchone()
            permission = {'context': {'ownership': 'container', 'permission': {'workspace_id': grant['workspace_id'],
                'resource_key': grant['resource_key'], 'unit_key': grant['unit_key']}}}
            require_resource_permission(db, permission)
        self.change_api(newDocuments=[EXTRA])
        self.render(BASE_DOM.replace(b'</html>', EXTRA_DOM + b'</html>'))
        self.assertEqual(self.refresh('2099-01-01T00:00:00Z'), 'blocked')
        with self.repo.connection() as db, self.assertRaises(RouteChanged):
            require_resource_permission(db, permission)
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            row = dict(db.execute('SELECT record_key,revision,workspace_id,payload FROM discovery_records WHERE source_id=?', (self.source,)).fetchone())
            grants = db.execute('SELECT workspace_id,payload FROM ingestion_resource_grants WHERE source_id=? AND active=1', (self.source,)).fetchall()
            require_resource_permission(db, permission)
        self.assertEqual(row['record_key'], first['record_key'])
        self.assertEqual(row['revision'], first['revision'] + 1)
        self.assertEqual(row['workspace_id'], self.parent_workspace['id'])
        self.assertEqual({json.loads(grant['payload'])['url'] for grant in grants},
                         {'https://organizer.example.org/docs/opening.pdf', 'https://organizer.example.org/docs/answers.pdf'})
        proof = json.loads(row['payload'])['listing_evidence']['auxiliary_proof']
        self.assertEqual(proof['discovered_publication_lists'], [{'pointer': '/newDocuments',
            'fields': {'file_literal': '/download', 'title': '/display', 'date_literal': '/published'}}])
        captured = evidence_context(self.repo, self.source, row['record_key'], row['revision'])['record']
        self.assertEqual(len(captured['observed_links']), 2)
        altered = deepcopy(captured)
        altered['listing_evidence']['auxiliary_proof']['discovered_publication_lists'][0]['fields']['title'] = '/other'
        with self.assertRaises(ValueError):
            replay_auxiliary_record(altered)
        self.assertEqual(SourceRegistry(self.repo).get(self.source)['reader']['reader_revision'], original_reader)
        self.assertEqual(self.refresh('2099-01-02T00:00:00Z'), 'blocked')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT revision FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0], row['revision'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchone()[0], 2)

    def test_removed_document_loses_permission_before_readmission(self):
        self.prepare_automatic()
        self.change_api(newDocuments=[EXTRA])
        self.render(BASE_DOM.replace(b'</html>', EXTRA_DOM + b'</html>'))
        self.assertEqual(self.refresh(), 'blocked')
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            grants = db.execute('SELECT * FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchall()
            extra = next(grant for grant in grants if json.loads(grant['payload'])['url'].endswith('/answers.pdf'))
            permission = {'context': {'ownership': 'container', 'permission': {'workspace_id': extra['workspace_id'],
                'resource_key': extra['resource_key'], 'unit_key': extra['unit_key']}}}
            require_resource_permission(db, permission)
        self.change_api(newDocuments=[])
        self.render(BASE_DOM)
        self.assertEqual(self.refresh('2099-01-01T00:00:00Z'), 'blocked')
        with self.repo.connection() as db, self.assertRaises(RouteChanged):
            require_resource_permission(db, permission)

    def test_old_record_replays_when_its_capture_had_an_ignored_list(self):
        self.prepare_automatic()
        self.change_api(newDocuments=[EXTRA])
        self.render(BASE_DOM.replace(b'</html>', EXTRA_DOM + b'</html>'))
        with patch('collectors.auxiliary_dynamic_lists.additional_publication_lists', return_value=[]):
            self.assertEqual(self.refresh(), 'blocked')
            self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            old = dict(db.execute('SELECT record_key,revision,payload FROM discovery_records WHERE source_id=?', (self.source,)).fetchone())
        self.assertNotIn('discovered_publication_lists', json.loads(old['payload'])['listing_evidence']['auxiliary_proof'])
        self.assertEqual(len(evidence_context(self.repo, self.source, old['record_key'], old['revision'])['record']['observed_links']), 1)
        self.assertEqual(self.refresh('2099-01-01T00:00:00Z'), 'blocked')
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        with self.repo.connection() as db:
            new = dict(db.execute('SELECT record_key,revision FROM discovery_records WHERE source_id=?', (self.source,)).fetchone())
        self.assertEqual(new['revision'], old['revision'] + 1)
        self.assertEqual(len(evidence_context(self.repo, self.source, new['record_key'], new['revision'])['record']['observed_links']), 2)

    def test_unrendered_new_document_does_not_receive_a_grant(self):
        self.prepare_automatic()
        self.assertEqual(self.refresh(), 'blocked')
        self.assertEqual(self.run_worker('ingestion_admission'), 'admitted')
        self.change_api(newDocuments=[EXTRA])
        self.assertEqual(self.refresh('2099-01-01T00:00:00Z'), 'ready')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants WHERE source_id=?', (self.source,)).fetchone()[0], 1)


class DynamicSqliteTest(DynamicAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class DynamicPostgresTest(DynamicAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
