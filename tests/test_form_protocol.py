import html
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from backend.collectors.form_protocol import form_listing, form_document
from backend.collectors.registry import collect_target
from backend.collectors.sources import collect
from tests.collector_config import register_source


class PublicFormPublisher:
    def __init__(self):
        self.requests, self.searches, self.downloads = [], 0, []
        self.action = '/search'
        self.omit_first = False
        self.bad_download = False
        self.unsupported_event = False
        self.pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()

    def page(self, fields, rows=()):
        inputs = ''.join(f'<input name="{key}" value="{html.escape(value)}">' for key, value in fields.items())
        buttons = '<button name="find">Pesquisar</button><select name="org"><option value="18" selected>Institution 18</option><option value="21">Institution 21</option></select>'
        table = ''.join(f'<tr><td>{date}</td><td>{title}</td><td><a href="#" onclick="{event}">Baixar</a></td></tr>'
                        for date, title, event in rows)
        return f'<form id="search" action="{self.action}">{inputs}{buttons}<table>{table}</table></form>'.encode()

    def fetch(self, url, data=None, **options):
        self.requests.append({'url': url, 'data': data, **options})
        if data is None:
            return self.page({'state': 'initial', 'from': '', 'to': '', 'kind': '0'})
        values = {key: value[0] for key, value in parse_qs(data.decode()).items()}
        if values['source'] == 'find':
            self.searches += 1
            items = [('29/10/2026', 'Diario institution 18 edition 20/2026'), ('28/10/2026', 'Diario institution 18 edition 19/2026')]
            if self.omit_first and self.searches > 1:
                items = items[1:]
            if self.searches % 2 == 0:
                items.reverse()
            rows = [(date, title, "submitForm('search',1,{source:'download-" + str(self.searches) + '-' + str(index) + "'});return false;")
                    for index, (date, title) in enumerate(items)]
            if self.unsupported_event:
                rows[0] = (rows[0][0], rows[0][1], 'arbitraryCode()')
            return self.page({'state': 'refreshed-' + str(self.searches), **{key: values[key] for key in ('from', 'to', 'kind')}}, rows)
        self.downloads.append(values)
        if values['state'] != 'refreshed-' + str(self.searches):
            raise ValueError('Publisher rejected stale hidden state')
        return b'<h1>Session expired</h1>' if self.bad_download else self.pdf


class FormProtocolTest(unittest.TestCase):
    def setUp(self):
        self.source = register_source('https://publisher.org.br/search', adapter='form', role='gazette', config={
            'form': {'id': 'search', 'fields': {'from': '{from_date_br}', 'to': '{to_date_br}', 'kind': '0', 'org': '18'},
                     'event_parameter': 'source', 'submit_value': 'find', 'date_column': 0, 'title_column': 1, 'date_kind': 'availability'},
            'document': {'kind': 'gazette_edition'}, 'backfill': True})
        self.cursor = {'source': self.source['id'], 'start_date': '2026-10-26', 'end_date': '2026-10-30', 'page': 1}
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder.name})
        env.start()
        self.addCleanup(env.stop)
        self.publisher = PublicFormPublisher()
        network = patch('backend.collectors.form_protocol.fetch', side_effect=self.publisher.fetch)
        network.start()
        self.addCleanup(network.stop)

    def test_download_reopens_session_and_matches_publication_after_row_reordering(self):
        _, rows, _ = form_listing(self.source, self.cursor)
        descriptor = rows[0]['form_publication']
        body, evidence = form_document(self.source, descriptor)
        self.assertEqual(body, self.publisher.pdf)
        self.assertEqual(self.publisher.downloads[0]['source'], 'download-2-1')
        self.assertEqual(self.publisher.downloads[0]['state'], 'refreshed-2')
        self.assertEqual(len(evidence), 3)
        self.assertIs(self.publisher.requests[-1]['cookie_jar'], self.publisher.requests[-2]['cookie_jar'])
        self.assertNotIn('refreshed', json.dumps(descriptor))
        self.assertIsNone(rows[0]['published_at'])
        self.assertEqual(rows[0]['available_at'], '2026-10-29')

    def test_real_collector_extracts_pdf_and_resumes_cached_publications(self):
        first = collect(self.source['id'], search_cursor=self.cursor, document_limit=1)
        cursor = first['search_batch']['next_cursor']
        second = collect(self.source['id'], search_cursor=cursor, document_offset=first['document_batch']['next_offset'], document_limit=1)
        self.assertEqual(first['status'], 'partial')
        self.assertEqual(first['observations'][0]['documents'][0]['status'], 'extracted')
        self.assertEqual(second['observations'][1]['documents'][0]['status'], 'extracted')
        self.assertTrue(second['search_batch']['cached_listing'])
        self.assertEqual(len(self.publisher.downloads), 2)

    def test_missing_publication_never_downloads_a_different_edition(self):
        _, rows, _ = form_listing(self.source, self.cursor)
        self.publisher.omit_first = True
        with self.assertRaisesRegex(ValueError, 'not present'):
            form_document(self.source, rows[0]['form_publication'])
        self.assertEqual(self.publisher.downloads, [])

    def test_unobserved_choice_and_cross_origin_submission_are_rejected(self):
        self.source['config']['form']['fields']['org'] = '99'
        with self.assertRaisesRegex(ValueError, 'choice was not observed'):
            form_listing(self.source, self.cursor)
        self.source['config']['form']['fields']['org'] = '18'
        self.publisher.action = 'https://another.org.br/submit'
        with self.assertRaisesRegex(ValueError, 'outside its configured origin'):
            form_listing(self.source, self.cursor)

    def test_javascript_is_not_executed_and_html_download_is_not_accepted_as_pdf(self):
        self.publisher.unsupported_event = True
        with self.assertRaisesRegex(ValueError, 'no supported literal download event'):
            form_listing(self.source, self.cursor)
        self.publisher.unsupported_event = False
        _, rows, _ = form_listing(self.source, self.cursor)
        self.publisher.bad_download = True
        with self.assertRaisesRegex(ValueError, 'did not return a PDF'):
            form_document(self.source, rows[0]['form_publication'])

    def test_large_window_is_rejected_without_silently_truncating_a_form_query(self):
        with self.assertRaisesRegex(ValueError, 'at most eight dates'):
            form_listing(self.source, {**self.cursor, 'start_date': '2026-09-01'})
        self.assertEqual(self.publisher.requests, [])
