"""Semantic attachment dates remain scoped and replay-bound to their own link."""
import unittest

from app.ingestion_attachment_dates import validate_publication_metadata
from app.ingestion_inspection_cpu import inspect_page


class AttachmentDateTest(unittest.TestCase):
    def link(self, fragment):
        body = ('<main><h1>Concurso publico Edital 01/2026</h1>' + fragment + '</main>').encode()
        return inspect_page(body, 'https://publisher.example.org/concurso', {'html_tag': 'main'})['links'][0]

    def test_explicit_date_preserves_literal_structure(self):
        link = self.link('<article><a href="edital.pdf">Edital</a>'
            '<time itemprop="datePublished" datetime="2026-11-03">Publicado em 03/11</time></article>')
        self.assertEqual(link['published_at'], '2026-11-03')
        self.assertEqual(link['publication_evidence']['dates'][0]['text'], 'Publicado em 03/11')
        validate_publication_metadata(link)
        link['published_at'] = '2026-11-04'
        with self.assertRaisesRegex(ValueError, 'disagrees'):
            validate_publication_metadata(link)

    def test_missing_changed_ambiguous_invalid_and_parent_dates_remain_unknown(self):
        anchor = '<a href="edital.pdf">Edital</a>'
        date = '<time itemprop="datePublished" datetime="2026-11-03">03/11</time>'
        fragments = [anchor, date + anchor, '<article>' + anchor + '</article>' + date,
            '<article>' + anchor + date.replace('datePublished', 'dateModified') + '</article>',
            '<article>' + anchor + date * 2 + '</article>',
            '<article>' + anchor + date + '<a href="outro.pdf">Outro</a></article>',
            '<article>' + anchor + date.replace('2026-11-03', '2026-02-30') + '</article>',
            '<article>' + anchor + date.replace('2026-11-03', '2026-11-03T14:00:00') + '</article>',
            '<article>' + anchor + date.replace('<time ', '<time style="display:none" ') + '</article>']
        for fragment in fragments:
            with self.subTest(fragment=fragment):
                link = self.link(fragment)
                self.assertIsNone(link['published_at'])
                validate_publication_metadata(link)

    def test_anchor_time_and_aware_timestamp_are_supported(self):
        link = self.link('<a href="edital.pdf">Edital <time itemprop="datePublished" '
            'datetime="2026-11-03T14:00:00-03:00">03/11</time></a>')
        self.assertEqual(link['published_at'], '2026-11-03T14:00:00-03:00')
        validate_publication_metadata(link)


class AttachmentSemanticMarkerTest(unittest.TestCase):
    def record(self, content):
        from collectors.listing_records import parse_record_listing
        source = {'url': 'https://publisher.example.org/concurso', 'allowed_hosts': ['publisher.example.org'], 'path_prefix': '/concurso', 'config': {'listing_tag': 'main', 'record_reader': {'record': {'tag': 'main'}, 'kind': 'contest_candidate',
            'self_link': True, 'fields': {'title': {'tag': 'h1'}}}}}
        return parse_record_listing(('<main><h1>Edital 01/2026</h1>' + content + '</main>').encode(),
            source, 'https://publisher.example.org/concurso')[0][0]

    def test_only_attachment_semantics_change_record_link_evidence(self):
        link = '<article><a href="edital.pdf">Edital</a><time itemprop="datePublished" datetime="2026-11-03">03/11</time></article>'
        original = self.record(link)['observed_links']
        self.assertNotEqual(original, self.record(link.replace('datePublished', 'dateModified'))['observed_links'])
        self.assertNotEqual(original, self.record(link.replace('2026-11-03', '2026-11-04'))['observed_links'])
        self.assertEqual(original, self.record(link + '<time itemprop="dateModified" datetime="2026-11-05">Site</time>')['observed_links'])
        self.assertEqual(original, self.record(link + '<time itemprop="datePublished" datetime="2026-11-05">Site</time>')['observed_links'])
