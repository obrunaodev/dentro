import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from test_link_migration import LinkMigrationTest
from collectors.fetch_recovery import replacement_links, fetch_exclusion, recovered_html_scope
from app.collection import configured_targets
from app.fetch_recovery import fetch_document, FetchUnavailable, authorized_recovery
from app.linked_resources import store_linked_resource, register_link
from app.document_links import attach_document_link
from app.worker import process_job


class DeterministicFetchTest(LinkMigrationTest):
    def setUp(self):
        super().setUp()
        self.root = 'https://publisher.example.org'
        self.context = {'url': self.root + '/concurso/2026', 'title': 'Concurso público — Edital 1/2026',
                        'notice_identifiers': [{'identifier': '1/2026'}],
                        'source_definition': configured_targets(self.repo)[0]}
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.archive = Path(folder.name) / 'source-archive'
        env = patch.dict(os.environ, {'DENTRO_DATA_DIR': folder.name, 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0',
                                     'DENTRO_DEFER_PDF_EXTRACTION': '1', 'DENTRO_CONTEST_FIRST': '0'})
        env.start(); self.addCleanup(env.stop)

    def queued(self, url):
        self.context['documents'] = [{'url': self.context['url'], 'status': 'extracted', 'media_type': 'text/html',
            'pages': [{'page': None, 'text': 'Concurso público Edital 1/2026.'}],
            'sha256': 'a' * 64, 'related_pages': [{'url': url, 'label': 'Edital 1/2026'}]}]
        with self.repo.connection() as db:
            run = db.execute("INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,'partial',?,'{}')",
                             (self.source, '2026-11-02T10:00:00Z'))
            row = db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                             (run.lastrowid, json.dumps(self.context))).fetchone()
        self.context['id'] = row['id']
        register_link(self.repo, self.source, self.context, self.context['url'], url)
        return self.queue.claim(['document_links'])

    def test_missing_url_recovers_only_one_identity_matched_official_link_and_keeps_shared_provenance(self):
        failed, replacement = self.root + '/missing.pdf', self.root + '/new-edital.pdf'
        page = b'<main><a href="/new-edital.pdf">Edital de abertura 1/2026</a></main>'
        job = self.queued(failed)
        def download(url, **options):
            if url == failed:
                raise HTTPError(url, 404, 'Missing', {}, None)
            if url == replacement:
                return b'%PDF-1.4\nfixture retained for deferred extraction'
            return page
        with patch('collectors.documents.fetch', side_effect=download), patch('app.fetch_recovery.fetch', side_effect=download):
            document = fetch_document(self.repo, job, self.context)
            store_linked_resource(self.repo, job, document)
            self.queue.finish(job)
            attached = self.queue.claim(['document_link_attach'])
            result = attach_document_link(self.repo, attached)
        self.assertIsNotNone(attached)
        self.assertEqual(result['downloaded'], 1)
        stored_observation = self.repo.source_observations(result['run_id'])[0]
        self.assertTrue(any(doc['url'] == replacement for doc in stored_observation['documents']))
        self.assertEqual(document['url'], replacement)
        self.assertEqual(document['fetch_recovery']['outcome'], 'recovered')
        self.assertTrue(authorized_recovery(self.source, document, failed, self.context, self.archive))
        other = {**self.context, 'notice_identifiers': [{'identifier': '2/2026'}]}
        self.assertFalse(authorized_recovery(self.source, document, failed, other, self.archive))
        stored = self.queue.get(job['job_key'])['payload']['fetch_recovery']
        self.assertEqual(stored['requested_url'], failed)
        self.assertTrue((self.archive / stored['evidence']['page_archive_key']).exists())
        from app.workspace_views import workspace_fetches
        status = workspace_fetches(self.repo, [failed])[failed]
        self.assertEqual(status['resolved_url'], replacement)
        self.assertEqual(status['state'], 'succeeded')

    def test_ambiguous_and_unofficial_replacements_are_not_selected(self):
        failed = self.root + '/missing.pdf'
        for html in (b'<a href="https://unrelated.example.org/edital.pdf">Edital 1/2026</a>',
                     b'<a href="/a.pdf">Edital 1/2026</a><a href="/b.pdf">Edital 1/2026</a>',
                     b'<a href="/other.pdf">Edital 2/2026</a>'):
            self.assertEqual(replacement_links(self.source, failed, self.context['url'], html, self.context), [])
        self.assertEqual(replacement_links(self.source, failed, self.context['source_definition']['url'],
            b'<a href="/other-department.pdf">Edital 1/2026</a>', self.context), [])

    def test_pdf_viewer_resolves_literal_embed_without_changing_requested_url(self):
        failed = self.root + '/viewer.pdf'
        job = self.queued(failed)
        def download(url, **options):
            return b'<iframe src="/content.pdf"></iframe>' if url == failed else b'%PDF-1.4\nretained fixture'
        with patch('collectors.documents.fetch', side_effect=download), patch('app.fetch_recovery.fetch', return_value=b'<main>No replacement</main>'):
            document = fetch_document(self.repo, job, self.context)
        self.assertEqual(document['url'], self.root + '/content.pdf')
        self.assertEqual(document['fetch_recovery']['evidence']['basis'], 'viewer_embed')

    def test_html_scope_requires_matching_heading_in_semantic_container(self):
        body = b'<main><h1>Edital 1/2026</h1><p>Concurso publico.</p></main>'
        self.assertEqual(recovered_html_scope(body, self.context), 'main')
        self.assertIsNone(recovered_html_scope(body.replace(b'1/2026', b'2/2026'), self.context))
        self.assertIsNone(recovered_html_scope(body, {}))
        self.context['source_definition']['config']['document'] = {'html_class': 'obsolete'}
        job = self.queued(self.context['url'])
        with patch('collectors.documents.fetch', return_value=body):
            document = fetch_document(self.repo, job, self.context)
        self.assertEqual(document['fetch_recovery']['evidence']['tag'], 'main')
        self.assertEqual(document['status'], 'extracted')
        self.assertEqual(self.context['source_definition']['config']['document']['html_class'], 'obsolete')

    def test_unresolved_missing_link_has_a_receipt_and_does_not_repeat_identical_attempts(self):
        job = self.queued(self.context['url'])
        with patch('collectors.documents.fetch', side_effect=HTTPError(self.context['url'], 404, 'Missing', {}, None)), \
                patch('app.fetch_recovery.fetch', return_value=b'<main>No replacement</main>'):
            with self.assertRaises(FetchUnavailable):
                fetch_document(self.repo, job, self.context)
        receipt = self.queue.get(job['job_key'])['payload']['fetch_recovery']
        self.assertEqual(receipt['outcome'], 'unresolved')
        self.assertLessEqual(len(receipt['pages_checked']), 2)

    def test_timeout_keeps_bounded_retry_and_increases_request_timeout(self):
        job = self.queued(self.context['url'])
        job['attempts'] = 3
        with patch('collectors.documents.fetch', side_effect=TimeoutError('timeout')) as request:
            with self.assertRaises(TimeoutError):
                fetch_document(self.repo, job, self.context)
        self.assertEqual(request.call_args.kwargs['timeout'], 20)
        self.assertEqual(self.queue.get(job['job_key'])['payload']['fetch_recovery']['outcome'], 'retry')

    def test_successful_retry_clears_an_older_failure_receipt(self):
        job = self.queued(self.root + '/edital.pdf')
        job['payload']['fetch_recovery'] = {'outcome': 'unresolved'}
        with patch('collectors.documents.fetch', return_value=b'%PDF-1.4\nretained fixture'):
            document = fetch_document(self.repo, job, self.context)
        self.assertEqual(document['media_type'], 'application/pdf')
        self.assertEqual(self.queue.get(job['job_key'])['payload']['fetch_recovery']['outcome'], 'available')

    def test_unsupported_binary_is_not_accepted_as_html(self):
        job = self.queued(self.root + '/edital.doc')
        with patch('collectors.documents.fetch', return_value=b'\xd0\xcf\x11\xe0binary'):
            with self.assertRaisesRegex(FetchUnavailable, 'unsupported_format'):
                fetch_document(self.repo, job, self.context)
        self.assertEqual(self.queue.get(job['job_key'])['payload']['fetch_recovery']['outcome'], 'needs_reader')

    def test_worker_cancels_permanent_fetch_failure_without_claiming_a_download(self):
        job = self.queued(self.root + '/edital.doc')
        with patch('collectors.documents.fetch', return_value=b'\xd0\xcf\x11\xe0binary'):
            result = process_job(self.repo, self.queue, job, '/tmp/unused-fetch-snapshot')
        self.assertEqual(result, 'cancelled')
        stored = self.queue.get(job['job_key'])
        self.assertEqual(stored['state'], 'cancelled')
        self.assertIn('unsupported_format', stored['last_error'])
        self.assertEqual(register_link(self.repo, self.source, self.context, self.context['url'], job['payload']['url']), 0)
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'cancelled')
        from app.workspace_views import workspace_fetches
        self.assertEqual(workspace_fetches(self.repo, [job['payload']['url']])[job['payload']['url']]['outcome'], 'needs_reader')

    def test_legacy_file_and_faq_are_excluded_before_network_access(self):
        old = self.root + '/W05CONCURSO1996EDITALDERESULTADO.pdf'
        self.assertEqual(fetch_exclusion(old, self.context), 'legacy_asset_before_catalog_window')
        history = copy.deepcopy(self.context); history['source_definition']['role'] = 'history'
        self.assertIsNone(fetch_exclusion(old, history))
        self.assertEqual(fetch_exclusion(self.root + '/faq/concursos', self.context), 'not_a_concurso_publication')
        job = self.queued(old)
        with patch('collectors.documents.fetch') as request:
            with self.assertRaises(FetchUnavailable):
                fetch_document(self.repo, job, self.context)
            request.assert_not_called()


if __name__ == '__main__':
    unittest.main()
