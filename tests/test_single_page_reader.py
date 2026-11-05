import copy
import tempfile
import unittest
from unittest.mock import patch

from backend.collectors.protocols import parse_html
from backend.collectors.sources import collect
from tests.collector_config import register_source, source_definition


class SinglePageReaderTest(unittest.TestCase):
    def setUp(self):
        self.config = {'listing_tag': 'main', 'document': {'html_tag': 'main'}, 'record_reader': {
            'self_link': True, 'record': {'tag': 'main'}, 'kind': 'contest_candidate', 'fields': {'title': {'tag': 'h1'}}}}
        self.source = register_source('https://publisher.example.org/concursos/one', role='organizer',
            path_prefix='/concursos/one', config=self.config)

    def test_the_current_page_is_one_record_without_a_self_referencing_anchor(self):
        body = b'<nav><a href="/other">Other</a></nav><main><h1>Concurso publico - Edital 01/2026</h1><a href="file.pdf">Edital</a></main>'
        records, metadata = parse_html(body, self.source, self.source['url'])
        record, = records
        self.assertEqual(record['url'], self.source['url'])
        self.assertEqual(record['title'], 'Concurso publico - Edital 01/2026')
        self.assertIsNone(record['institution'])
        self.assertIsNone(record['published_at'])
        self.assertIsNone(record['original_published_at'])
        self.assertEqual(record['field_evidence']['title']['literal'], record['title'])
        self.assertEqual(len(record['observed_links']), 1)
        self.assertEqual(metadata['raw_rows'], 1)
        self.assertEqual(metadata['exhaustion'], 'explicit_end')
        self.assertIsNone(metadata['next_url'])

    def test_changed_headings_on_a_reused_url_are_distinct_record_identities(self):
        first, _ = parse_html(b'<main><h1>Concurso publico - Edital 01/2026</h1></main>', self.source, self.source['url'])
        second, _ = parse_html(b'<main><h1>Concurso publico - Edital 01/2027</h1></main>', self.source, self.source['url'])
        self.assertNotEqual(first[0]['record_key'], second[0]['record_key'])

    def test_multiple_contest_bodies_or_titles_cannot_claim_a_single_page(self):
        for body in (b'<main><h1>Edital 01/2026</h1></main><main><h1>Edital 02/2026</h1></main>',
                     b'<main><h1>Edital 01/2026</h1><h1>Edital 02/2026</h1></main>'):
            with self.assertRaisesRegex(ValueError, 'ambiguous'):
                parse_html(body, self.source, self.source['url'])

    def test_missing_body_or_title_is_not_a_verified_empty_page(self):
        for body in (b'<div>Loading...</div>', b'<main><p>Loading...</p></main>'):
            with self.assertRaises(ValueError):
                parse_html(body, self.source, self.source['url'])

    def test_a_continuation_cannot_be_hidden_by_the_single_page_declaration(self):
        body = b'<main><h1>Edital 01/2026</h1><a rel="next" href="/concursos/one/next">Next</a></main>'
        with self.assertRaisesRegex(ValueError, 'contradicts'):
            parse_html(body, self.source, self.source['url'])

    def test_single_page_mode_rejects_competing_links_and_missing_title_selectors(self):
        changes = ({'self_link': 'true'}, {'link': {'tag': 'a'}}, {'fields': {}}, {'kind': 'listing'},
                   {'record': None}, {'fields': {'title': None}})
        for change in changes:
            config = copy.deepcopy(self.config)
            config['record_reader'].update(change)
            with self.assertRaises(ValueError):
                source_definition(config=config)

    def test_collection_archives_one_finite_page_without_downloading_its_links(self):
        body = b'<main><h1>Concurso publico - Edital 01/2026</h1><a href="https://storage.example.org/file.pdf">Edital</a></main>'
        with tempfile.TemporaryDirectory() as root, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': root}), \
                patch('backend.collectors.sources.fetch', return_value=body) as transport:
            result = collect(self.source['id'], document_limit=10, page_limit=3)
        self.assertEqual(transport.call_count, 1)
        self.assertEqual(len(result['observations']), 1)
        self.assertTrue(result['search_batch']['listing_complete'])
        self.assertEqual(result['observations'][0]['record_type'], 'contest_candidate')
        self.assertEqual(result['observations'][0]['listing_evidence']['sha256'], result['sha256'])
        self.assertNotIn('document', result['observations'][0])
