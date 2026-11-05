"""Replay captured decoding proofs through real listing, inspection and archive-only repair paths."""
import hashlib
import json
import os
import unittest
from unittest.mock import patch

from collectors.html_encoding import encoding_evidence
from collectors.http_cache import _ResponseBody
from app.ingestion_container_refresh import dispatch_container_refreshes
from app.ingestion_downloads import _archive_download
from app.ingestion_fetch import begin_fetch, complete_fetch
from app.ingestion_html import scoped_html_projection
from app.ingestion_html_refresh import dispatch_html_refreshes
from app.ingestion_permissions import require_resource_permission
from app.ingestion_routes import RouteChanged
from app.ingestion_storage import transaction
from app.worker import process_job
from test_ingestion_container_reuse import ContainerReuseAssertions
from test_ingestion_html import HtmlConsumerAssertions
import test_ingestion_contracts as contracts


def captured(text, charset='iso-8859-1', declaration='iso-8859-1'):
    body = text.encode(charset)
    return _ResponseBody(body, {'content_type': 'text/html; charset=' + declaration,
                              'sha256': hashlib.sha256(body).hexdigest()})


class EncodingAssertions:
    prepare = ContainerReuseAssertions.prepare
    record = ContainerReuseAssertions.record
    retain = ContainerReuseAssertions.retain
    job = ContainerReuseAssertions.job
    candidate = ContainerReuseAssertions.candidate
    run_inspection_fetch = ContainerReuseAssertions.run_inspection_fetch
    completed_container = ContainerReuseAssertions.completed_container
    drain = ContainerReuseAssertions.drain
    pending = HtmlConsumerAssertions.pending

    def test_declared_latin_listing_retains_decoder_in_archived_admission(self):
        from test_ingestion_listing_redirects import ListingRedirectAssertions
        from app.ingestion_listing import enumerate_listing
        from app.ingestion_admission import admit_record
        ListingRedirectAssertions.configure(self, "html")
        html = ('<html><meta charset="utf-8"><main><article data-id="one">'
                '<h2>Concurso público Edital 01/2026</h2><span class="issuer">Instituto Oficial</span>'
                '<a href="https://publisher.example.org/journal/concurso/one">Detalhes</a>'
                '<time datetime="2026-11-04"></time></article><span class="end">Fim</span></main></html>')
        body = captured(html)
        body.http_evidence.update(status=200, final_url=self.entry['url'])
        with patch("collectors.sources.fetch", return_value=body):
            enumerate_listing(self.repo, self.queue.claim(["ingestion_listing"]))
        with self.repo.connection() as db:
            record = json.loads(db.execute("SELECT payload FROM discovery_records").fetchone()[0])
        self.assertEqual(record["title"], "Concurso público Edital 01/2026")
        self.assertEqual(record["listing_evidence"]["encoding_evidence"], encoding_evidence(body))
        self.assertEqual(admit_record(self.repo, self.queue.claim(["ingestion_admission"])).outcome, "admitted")

    def test_inspection_retains_http_decoder_after_archive_and_cpu_boundary(self):
        self.candidate()
        body = captured('<html><meta charset="utf-8"><main><h1>Concurso Público Edital 01/2026</h1>'
                        '<p>Inscrição e remuneração.</p></main></html>')
        self.assertEqual(self.run_inspection_fetch(body), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused'),
                         'inspection_verified')
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
        self.assertEqual(payload['encoding_evidence'], encoding_evidence(body))
        self.assertIn('Inscrição e remuneração', payload['text'])
        from app.ingestion_inspection_cpu import inspect_page
        with self.assertRaises(ValueError):
            inspect_page(body + b' ', payload['url'], payload['selector'], payload['encoding_evidence'])

    def test_idle_old_inspection_requalifies_from_archive_once_without_network_or_budget_reset(self):
        context = self.completed_container(1)
        inspection = context['inspection']
        with transaction(self.repo) as db:
            old = {key: value for key, value in inspection.items() if key != 'encoding_evidence'}
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?', (json.dumps(old),))
            resource = db.execute('SELECT resource_key FROM ingestion_resource_grants').fetchone()[0]
        with transaction(self.repo) as db:
            from app.ingestion_permissions import _current_grant
            grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE resource_key=?', (resource,)).fetchone()
            self.assertFalse(_current_grant(db, grant, {'ownership': 'container'}))
        self.assertEqual(len(dispatch_container_refreshes(self.repo, {self.source})), 1)
        self.assertEqual(dispatch_container_refreshes(self.repo, {self.source}), [])
        job = self.queue.claim(['ingestion_inspection'])
        with patch('app.ingestion_inspection.fetch', side_effect=AssertionError('repair must not download')):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused'), 'awaiting_inspection_cpu')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused'),
                         'inspection_verified')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/unused'), 'admitted')
        self.drain()
        with self.repo.connection() as db:
            current = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            budget = json.loads(db.execute('SELECT budget FROM discovery_records').fetchone()[0])
        self.assertEqual(current['sha256'], inspection['sha256'])
        self.assertEqual(current['archive_key'], inspection['archive_key'])
        self.assertEqual(current['encoding_evidence']['policy'], 2)
        self.assertEqual(budget['page_fetches'], 1)
        self.assertEqual(budget['active_seconds'], 60)

    def test_already_fetched_old_cpu_input_requalifies_without_downloading(self):
        self.candidate()
        page = b'<html><main><h1>Concurso publico Edital 01/2026</h1></main></html>'
        self.run_inspection_fetch(page)
        with transaction(self.repo) as db:
            row = db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()
            old = json.loads(row[0])
            old.pop('encoding_evidence')
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?', (json.dumps(old),))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused'),
                         'inspection_verified')
        with self.repo.connection() as db:
            current = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
        self.assertEqual(current['encoding_evidence'], encoding_evidence(page))

    def test_same_raw_bytes_with_changed_declared_charset_create_new_semantics(self):
        job = self.pending()
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_fetch import request_fetch
        body = '<html><article>Concurso publico Edital 01/2026.</article></html>'
        with patch('app.ingestion_downloads.fetch', return_value=captured(body)):
            download_owned_resource(self.repo, job)
        resource = job['payload']['resource_key']
        request_fetch(self.repo, resource, self.source, 1, force=True)
        with patch('app.ingestion_downloads.fetch', return_value=captured(body, 'utf-8', 'utf-8')):
            download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        with self.repo.connection() as db:
            state = db.execute('SELECT raw_revision,semantic_generation FROM ingestion_resource_state WHERE resource_key=?',
                               (resource,)).fetchone()
            self.assertEqual((state['raw_revision'], state['semantic_generation']), (1, 2))
            receipts = [json.loads(row[0])['html_decoding']['charset'] for row in db.execute(
                'SELECT payload FROM resource_semantics WHERE resource_key=? ORDER BY generation', (resource,)).fetchall()]
            self.assertEqual(receipts, ['iso-8859-1', 'utf-8'])

    def old_html(self, body):
        job = self.pending()
        execution = begin_fetch(self.repo, job)
        document = _archive_download(body, job['payload'].get('url', 'https://publisher.example.org/journal/notice.html'))
        projection = scoped_html_projection(body, document['url'], {'html_tag': 'article'})
        projection.pop('html_decoding')
        projection['policy_version'] = 1
        complete_fetch(self.repo, job, execution['id'], document, projection, policy_version=1)
        return job['payload']['resource_key'], document

    def test_idle_html_repair_preserves_raw_version_and_creates_new_interpretation(self):
        body = captured('<html><meta charset="utf-8"><article>Concurso público Edital 01/2026. Inscrição.</article></html>')
        resource, document = self.old_html(body)
        from app.ingestion_resource_handoffs import materialize_resource
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        with transaction(self.repo) as db:
            target = json.loads(db.execute('SELECT desired_input FROM contest_resources').fetchone()[0])
            with self.assertRaises(RouteChanged):
                require_resource_permission(db, target)
        with self.repo.connection() as db:
            original = db.execute('SELECT payload FROM resource_versions WHERE resource_key=?', (resource,)).fetchone()[0]
            from app.ingestion_workspace_text import _html_page
            with self.assertRaises(RouteChanged):
                _html_page(db, resource, 1, True, None)
        self.assertEqual(len(dispatch_html_refreshes(self.repo, {self.source})), 1)
        # Cursor wraps, but an identical input never revives its existing attempt.
        self.assertEqual(dispatch_html_refreshes(self.repo, {self.source}), [])
        self.assertEqual(dispatch_html_refreshes(self.repo, {self.source}), [])
        job = self.queue.claim(['ingestion_html_refresh'])
        with patch('app.ingestion_downloads.fetch', side_effect=AssertionError('repair must not download')):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused'), 'html_requalified')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT payload FROM resource_versions WHERE resource_key=?', (resource,)).fetchone()[0], original)
            state = db.execute('SELECT raw_revision,semantic_generation FROM ingestion_resource_state WHERE resource_key=?', (resource,)).fetchone()
            self.assertEqual((state['raw_revision'], state['semantic_generation']), (1, 2))
            projection = json.loads(db.execute('SELECT payload FROM resource_semantics WHERE resource_key=? AND generation=2', (resource,)).fetchone()[0])
            self.assertEqual(projection['html_decoding']['charset'], 'iso-8859-1')
            self.assertIn('Inscrição', projection['text'])
            self.assertEqual(projection['policy_version'], 2)
            self.assertEqual(document['sha256'], hashlib.sha256(body).hexdigest())
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        from app.ingestion_extraction import reconcile_pdf
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        from app.ingestion_workspace_text import owned_text_batch
        with self.repo.connection() as db:
            association = db.execute('SELECT id,workspace_id FROM contest_resources').fetchone()
        content = owned_text_batch(self.repo, association['workspace_id'], association['id'])
        self.assertTrue(content['document_complete'])
        self.assertIn('Inscrição', content['pages'][0]['text'])

    def test_compound_repair_cursor_reaches_selected_grant_after_thirty_two_others(self):
        resource, _ = self.old_html(b'<html><article>Concurso publico Edital 01/2026.</article></html>')
        with transaction(self.repo) as db:
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants WHERE resource_key=?', (resource,)).fetchone())
            columns = list(grant)
            for index in range(32):
                other = {**grant, 'id': f'!unselected-{index:02}', 'source_id': 'unselected'}
                db.execute('INSERT INTO ingestion_resource_grants(' + ','.join(columns) + ') VALUES ('
                           + ','.join('?' for _ in columns) + ')', tuple(other[key] for key in columns))
        self.assertEqual(dispatch_html_refreshes(self.repo, {self.source}), [])
        self.assertEqual(len(dispatch_html_refreshes(self.repo, {self.source})), 1)
        self.assertEqual(dispatch_html_refreshes(self.repo, {self.source}), [])

    def test_bad_archive_does_not_block_healthy_grant_and_gap_clears_after_exact_recovery(self):
        resource, _ = self.old_html(b'<html><article>Concurso publico Edital 01/2026.</article></html>')
        from collectors.archive import read_public_archive
        from collectors.sources import archive_response
        with transaction(self.repo) as db:
            record = dict(db.execute('SELECT * FROM discovery_records WHERE source_id=?', (self.source,)).fetchone())
            payload = json.loads(record['payload'])
            receipt = payload['listing_evidence']
            _, original = read_public_archive(receipt['archive_key'], receipt['sha256'], 10485760)
            payload['listing_evidence']['archive_key'] = 'temporarily_missing/' + receipt['sha256']
            record.update(record_key='bad-archive', payload=json.dumps(payload))
            columns = list(record)
            db.execute('INSERT INTO discovery_records(' + ','.join(columns) + ') VALUES ('
                       + ','.join('?' for _ in columns) + ')', tuple(record[key] for key in columns))
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants WHERE resource_key=?', (resource,)).fetchone())
            grant.update(id='!bad-grant', record_key='bad-archive')
            columns = list(grant)
            db.execute('INSERT INTO ingestion_resource_grants(' + ','.join(columns) + ') VALUES ('
                       + ','.join('?' for _ in columns) + ')', tuple(grant[key] for key in columns))
        self.assertEqual(len(dispatch_html_refreshes(self.repo, {self.source})), 1)
        from app.ingestion_account_status import account_ingestion_issues
        issues = account_ingestion_issues(self.repo, [{'id': self.source, 'label': 'Official source'}])
        self.assertEqual(issues['file_refreshes']['total'], 1)
        self.assertEqual(issues['file_refreshes']['items'][0]['reason'], 'archive_missing_or_corrupt')
        self.assertEqual(account_ingestion_issues(self.repo, [])['file_refreshes']['total'], 0)
        archive_response('temporarily_missing', original, receipt['sha256'])
        dispatch_html_refreshes(self.repo, {self.source})  # Finish the bounded cursor before wrapping.
        self.assertEqual(len(dispatch_html_refreshes(self.repo, {self.source})), 1)
        self.assertEqual(account_ingestion_issues(self.repo, [{'id': self.source, 'label': 'Official source'}])['file_refreshes']['total'], 0)
        with self.repo.connection() as db:
            if not hasattr(db, 'raw'):
                plan = db.execute('EXPLAIN QUERY PLAN SELECT resource_key FROM ingestion_html_refresh_gaps WHERE source_id=?',
                                  (self.source,)).fetchall()
                self.assertIn('ingestion_html_refresh_gap_scope', str([tuple(row) for row in plan]))

    def test_dead_archive_failure_gets_one_recovery_episode_after_bytes_return(self):
        resource, document = self.old_html(b'<html><article>Concurso publico Edital 01/2026.</article></html>')
        self.assertEqual(len(dispatch_html_refreshes(self.repo, {self.source})), 1)
        from collectors.archive import read_public_archive
        path, _ = read_public_archive(document['archive_key'], document['sha256'], 10485760)
        held = path.with_suffix('.held')
        path.rename(held)
        self.addCleanup(lambda: held.rename(path) if held.exists() else None)
        with transaction(self.repo) as db:
            db.execute("UPDATE worker_jobs SET max_attempts=1 WHERE kind='ingestion_html_refresh'")
        failed = self.queue.claim(['ingestion_html_refresh'])
        self.assertEqual(process_job(self.repo, self.queue, failed, '/unused'), 'retry')
        for _ in range(3):
            self.assertEqual(dispatch_html_refreshes(self.repo, {self.source}), [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?', (failed['id'],)).fetchone()[0], 'dead')
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_html_refresh'").fetchone()[0], 1)
        held.rename(path)
        recovered = []
        for _ in range(4):
            recovered += dispatch_html_refreshes(self.repo, {self.source})
        self.assertEqual(len(recovered), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_html_refresh'").fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT recovery_job_id FROM ingestion_html_refresh_recoveries').fetchone()[0], recovered[0])
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_html_refresh']), '/unused'), 'html_requalified')

    def test_changed_reader_after_dead_attempt_has_a_new_bounded_input(self):
        resource, _ = self.old_html(b'<html><main><article>Concurso publico Edital 01/2026.</article></main></html>')
        first, = dispatch_html_refreshes(self.repo, {self.source})
        with transaction(self.repo) as db:
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE id=?", (first,))
        entry = self.registry.get(self.source)
        entry['definition']['config']['document'] = {'html_tag': 'main'}
        self.registry.revise(entry, entry['revision'], 'changed declared body fixture')
        self.entry = self.registry.get(self.source)
        from app.ingestion_registry import validate_reader_result
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        from app.ingestion_admission import admit_record
        record, = self.retain(self.record(document_url='https://publisher.example.org/journal/notice.html'))
        admit_record(self.repo, self.job(record))
        jobs = []
        for _ in range(3):
            jobs += dispatch_html_refreshes(self.repo, {self.source})
        self.assertEqual(len(jobs), 1)
        self.assertNotEqual(jobs[0], first)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_html_refresh']), '/unused'), 'html_requalified')
        with self.repo.connection() as db:
            projection = json.loads(db.execute('SELECT payload FROM resource_semantics WHERE resource_key=? ORDER BY generation DESC LIMIT 1',
                                               (resource,)).fetchone()[0])
            self.assertEqual(projection['selector'], {'tag': 'main', 'class': None})

    def test_gap_rebinds_to_new_record_revision_and_cursor_shape_is_validated(self):
        resource, _ = self.old_html(b'<html><article>Concurso publico Edital 01/2026.</article></html>')
        from app.ingestion_html_refresh import _record_archive_gap
        with self.repo.connection() as db:
            grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE resource_key=?', (resource,)).fetchone()
            row = {'resource_key': resource, 'grant_id': grant['id'], 'source_id': grant['source_id'],
                   'record_key': grant['record_key'], 'record_revision': grant['record_revision'], 'semantic_generation': 1}
        _record_archive_gap(self.repo, row)
        _record_archive_gap(self.repo, {**row, 'record_revision': row['record_revision'] + 1})
        with transaction(self.repo) as db:
            self.assertEqual(db.execute('SELECT record_revision FROM ingestion_html_refresh_gaps').fetchone()[0], row['record_revision'] + 1)
            db.execute('UPDATE discovery_records SET revision=? WHERE source_id=? AND record_key=?',
                       (row['record_revision'] + 1, row['source_id'], row['record_key']))
            db.execute('UPDATE ingestion_resource_grants SET record_revision=? WHERE id=?',
                       (row['record_revision'] + 1, row['grant_id']))
            db.execute("INSERT INTO ingestion_repair_cursors VALUES ('html_encoding',?,0)", (json.dumps({'resource': [], 'grant': ''}),))
        from app.ingestion_account_status import account_ingestion_issues
        self.assertEqual(account_ingestion_issues(self.repo, [{'id': self.source, 'label': 'Official source'}])['file_refreshes']['total'], 1)
        with self.assertRaisesRegex(ValueError, 'Invalid persisted HTML repair cursor'):
            dispatch_html_refreshes(self.repo, {self.source})

    def test_two_archive_gap_stages_share_one_latest_public_example(self):
        resource, _ = self.old_html(b'<html><article>Concurso publico Edital 01/2026.</article></html>')
        with transaction(self.repo) as db:
            grant = db.execute('SELECT * FROM ingestion_resource_grants WHERE resource_key=?', (resource,)).fetchone()
            db.execute('INSERT INTO ingestion_resource_refresh_gaps VALUES (?,?,?,?)',
                       (self.source, resource, 'archive_missing_or_corrupt', 10))
            db.execute('INSERT INTO ingestion_html_refresh_gaps VALUES (?,?,?,?,?,?,?,?)',
                       (resource, grant['id'], self.source, grant['record_key'], grant['record_revision'],
                        1, 'archive_missing_or_corrupt', 20))
        from app.ingestion_account_status import account_ingestion_issues
        summary = account_ingestion_issues(self.repo, [{'id': self.source, 'label': 'Official source'}])['file_refreshes']
        self.assertEqual(summary['total'], 2)
        self.assertEqual(len(summary['items']), 1)
        self.assertEqual(summary['items'][0]['checked_at'], 20)


class EncodingSqliteTest(EncodingAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class EncodingPostgresTest(EncodingSqliteTest):
    repository = contracts.IngestionPostgresTest.repository
