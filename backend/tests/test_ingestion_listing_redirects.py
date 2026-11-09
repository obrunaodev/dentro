"""Verify redirected listing bases through archived typed records and admission."""
import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_listing import enumerate_listing, request_listing
from app.ingestion_registry import validate_reader_result
from app.ingestion_storage import transaction
import test_ingestion_admission as admission
import test_ingestion_contracts as contracts


class ObservedBody(bytes):
    def __new__(cls, body, http=None, browser=None):
        value = super().__new__(cls, body)
        if http is not None:
            value.http_evidence = http
        if browser is not None:
            value.browser_evidence = browser
        return value


class ListingRedirectAssertions:
    prepare = admission.AdmissionAssertions.prepare
    record = admission.AdmissionAssertions.record

    def configure(self, adapter='json'):
        self.prepare()
        entry = self.registry.get(self.source)
        entry['definition']['adapter'] = adapter
        if adapter == 'json':
            entry['definition']['config']['pagination'] = {'parameter': 'page', 'next_path': 'next'}
        else:
            entry['definition']['config'] = {'listing_tag': 'main', 'record_reader': {'record': {'tag': 'article'},
                'link': {'tag': 'a'}, 'fields': {'title': {'tag': 'h2'},
                    'institution': {'tag': 'span', 'class': 'issuer'},
                    'published_at': {'tag': 'time', 'attribute': 'datetime'}},
                'id_attribute': 'data-id', 'kind': 'contest_candidate', 'end': {'class': 'end'}}}
        self.registry.revise(entry, entry['revision'], 'redirected listing fixture')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']})

    def claim(self):
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET available_at=0 WHERE kind='ingestion_listing' AND state='queued'")
        return self.queue.claim(['ingestion_listing'])

    def assert_archived_admission(self, count):
        for _ in range(count):
            job = self.queue.claim(['ingestion_admission'])
            self.assertIsNotNone(job)
            self.assertEqual(admit_record(self.repo, job).outcome, 'admitted')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_error_response_cannot_advance_or_create_candidates(self):
        self.configure('html')
        page = b'<html><head><title>Access denied</title></head><body><main><article data-id="one"><h2>Concurso publico - Edital 01/2026</h2><a href="concurso/one">Edital</a></article><p class="end">Fim</p></main></body></html>'
        with patch('collectors.sources.fetch', return_value=page):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,applied_generation,cursor FROM ingestion_listing_requests').fetchone()
            self.assertEqual(row['applied_generation'], 0)
            self.assertEqual(row['state'], 'ready')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_coverage WHERE state='bounded_complete'").fetchone()[0], 0)

    def test_json_redirect_relative_records_and_next_cursor_use_observed_base(self):
        self.configure()
        first_url = 'https://publisher.example.org/journal/list/?page=1'
        next_url = 'https://publisher.example.org/journal/list/?page=2'
        first = ObservedBody(json.dumps({'items': [self.record('one', url='concurso/one')],
            'end': False, 'next': '?page=2'}).encode(), {'status': 200, 'final_url': first_url})
        second = ObservedBody(json.dumps({'items': [self.record('two', notice='02/2026', url='concurso/two')],
            'end': True, 'next': None}).encode(), {'status': 200, 'final_url': next_url})
        with patch('collectors.sources.fetch', side_effect=[first, second]) as fetch:
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'idle')
        self.assertEqual(fetch.call_args_list[1].args[0], next_url)
        with self.repo.connection() as db:
            records = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM discovery_records ORDER BY record_key').fetchall()]
            runs = [json.loads(row['result']) for row in db.execute('SELECT result FROM source_runs ORDER BY rowid').fetchall()]
            coverage = db.execute("SELECT state FROM ingestion_coverage WHERE stage='listing_enumeration'").fetchone()[0]
        self.assertEqual({row['url'] for row in records}, {
            'https://publisher.example.org/journal/list/concurso/one',
            'https://publisher.example.org/journal/list/concurso/two'})
        self.assertEqual(coverage, 'bounded_complete')
        page = runs[0]['search_batch']['pages'][0]
        self.assertEqual(page['url'], first_url)
        self.assertEqual(page['requested_url'], 'https://publisher.example.org/journal?page=1')
        self.assertEqual(page['next_cursor']['next_url'], next_url)
        self.assertEqual(page['http_evidence']['final_url'], first_url)
        for record in records:
            self.assertIn(record['listing_evidence']['url'], (first_url, next_url))
            self.assertIn('requested_url', record['listing_evidence'])
        self.assert_archived_admission(2)

    def test_html_redirect_relative_card_replays_against_observed_url(self):
        self.configure('html')
        final = 'https://publisher.example.org/journal/archive/'
        html = b'<main><article data-id="one"><h2>Concurso publico - Edital 01/2026</h2><a href="concurso/one">Edital 01/2026</a><span class="issuer">Instituto de Pesquisa</span><time datetime="2026-11-04"></time></article><p class="end">Fim</p></main>'
        body = ObservedBody(html, {'status': 200, 'final_url': final})
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'idle')
        with self.repo.connection() as db:
            record = json.loads(db.execute('SELECT payload FROM discovery_records').fetchone()[0])
        self.assertEqual(record['url'], final + 'concurso/one')
        self.assertEqual(record['listing_evidence']['url'], final)
        self.assert_archived_admission(1)

    def test_browser_only_observation_is_retained_without_invented_http_status(self):
        self.configure()
        final = 'https://publisher.example.org/journal/rendered/'
        body = ObservedBody(json.dumps({'items': [self.record(url='concurso/one')], 'end': True}).encode(),
                            {}, {'url': final, 'elapsed_seconds': 1})
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'idle')
        with self.repo.connection() as db:
            run = json.loads(db.execute('SELECT result FROM source_runs').fetchone()[0])
            record = json.loads(db.execute('SELECT payload FROM discovery_records').fetchone()[0])
        page = run['search_batch']['pages'][0]
        self.assertEqual(page['browser_evidence']['url'], final)
        self.assertEqual(page['http_evidence'], {})
        self.assertEqual(record['url'], final + 'concurso/one')
        self.assert_archived_admission(1)

    def test_outside_namespace_final_url_cannot_admit_a_record(self):
        self.configure()
        payload = json.dumps({'items': [self.record()], 'end': True}).encode()
        for index, final in enumerate(('https://publisher.example.org/unrelated/',
                                       'https://unrelated.example.org/journal/',
                                       'http://publisher.example.org/journal/', 42)):
            with self.subTest(final=final):
                if index:
                    request_listing(self.repo, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']},
                                    refresh_token=f'2026-11-08T12:00:0{index}+00:00')
                with patch('collectors.sources.fetch', return_value=ObservedBody(payload, {'final_url': final})):
                    enumerate_listing(self.repo, self.claim())
                with self.repo.connection() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 0)
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_admission'").fetchone()[0], 0)

    def test_contradictory_browser_and_http_bases_are_rejected(self):
        self.configure()
        payload = json.dumps({'items': [self.record()], 'end': True}).encode()
        body = ObservedBody(payload, {'final_url': 'https://publisher.example.org/journal/a/'},
                            {'url': 'https://publisher.example.org/journal/b/'})
        with patch('collectors.sources.fetch', return_value=body):
            enumerate_listing(self.repo, self.claim())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 0)


class ListingRedirectSqliteTest(ListingRedirectAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ListingRedirectPostgresTest(ListingRedirectAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
