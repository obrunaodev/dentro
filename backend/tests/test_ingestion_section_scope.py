"""An archived section proves its own panel only, independently of current-root authorization."""
import base64
import copy
import gzip
import hashlib
import json
import unittest
from pathlib import Path

from app.ingestion_section_scope import section_projection
from collectors.institution_sections import parse_sections_listing

URL = 'https://public.example.org/concursos'
READER = {'mode': 'institution_sections', 'root': {'tag': 'div', 'class': 'main'}, 'purpose': {'tag': 'h1'},
    'group': {'tag': 'div', 'class': 'card'}, 'header': {'tag': 'div', 'class': 'card-header'},
    'control': {'tag': 'button'}, 'label': {'tag': 'span', 'class': 'text'},
    'panel': {'tag': 'div', 'class': 'collapse'}, 'standalone': {'tag': 'h2'}}
SOURCE = {'id': 'public-source', 'config': {'record_reader': READER}}


def group(key, label, content):
    return (f'<div class="card"><div class="card-header" id="head_{key}"><button '
        f'aria-controls="panel_{key}" data-target="#panel_{key}"><span class="text">{label}</span></button></div>'
        f'<div class="collapse" id="panel_{key}" aria-labelledby="head_{key}">{content}</div></div>')


def body(content):
    return ('<div class="main"><h1>Concursos públicos</h1><h4>2024</h4>' + content + '</div>').encode()


class SectionScopeTest(unittest.TestCase):
    def project(self, content, index=0):
        rows, _ = parse_sections_listing(content, SOURCE, URL)
        return section_projection(content, SOURCE, URL, rows[index])

    def test_scoped_original_tree_never_borrows_sibling_or_navigation_links(self):
        first = group('one', 'Analista', '<p>Publicação própria <a href="one.pdf">Edital de abertura</a></p>')
        second = group('two', 'Técnico', '<p>Outra publicação <a href="two.pdf">Edital de abertura</a></p>')
        content = body(first + second + '<a href="outside.pdf">Outro</a>')
        projection = self.project(content)
        self.assertEqual(projection['links'], [{'url': 'https://public.example.org/one.pdf', 'literal': 'one.pdf'}])
        self.assertNotIn('Outra publicação', projection['text'])
        self.assertEqual(projection['tree']['attributes']['id'], 'panel_one')
        self.assertEqual(projection['sha256'], hashlib.sha256(content).hexdigest())
        self.assertEqual(projection['section']['semantic_path'][-1], 'Analista')

    def test_exact_record_locator_and_full_pinned_descriptor_are_required(self):
        content = body(group('one', 'Analista', '<a href="one.pdf">Edital</a>'))
        rows, _ = parse_sections_listing(content, SOURCE, URL)
        original = section_projection(content, SOURCE, URL, rows[0])
        for field in ('locator', 'semantic_path'):
            changed = copy.deepcopy(rows[0])
            changed['record_locator'][field] = []
            with self.subTest(field=field), self.assertRaises(ValueError):
                section_projection(content, SOURCE, URL, changed)
        descriptor = {**original['section'], 'semantic_digest': '0' * 64}
        with self.assertRaises(ValueError):
            section_projection(content, SOURCE, URL, rows[0], descriptor)
        self.assertEqual(section_projection(content, SOURCE, URL, rows[0], original['section']), original)

    def test_retained_record_cannot_be_replayed_against_different_bytes_beyond_excerpt(self):
        content = body(group('one', 'Analista', '<p>' + 'x' * 6100 + 'A</p><a href="one.pdf">Edital</a>'))
        rows, _ = parse_sections_listing(content, SOURCE, URL)
        record = {**rows[0], 'listing_evidence': {'url': URL, 'sha256': hashlib.sha256(content).hexdigest()}}
        changed = content.replace(b'A</p>', b'B</p>')
        current = parse_sections_listing(changed, SOURCE, URL)[0][0]
        self.assertEqual(current['excerpt'], rows[0]['excerpt'])
        self.assertNotEqual(current['record_locator']['semantic_digest'], rows[0]['record_locator']['semantic_digest'])
        with self.assertRaisesRegex(ValueError, 'original archived receipt'):
            section_projection(changed, SOURCE, URL, record)

    def test_retained_listing_url_and_encoding_must_match_exact_input(self):
        from collectors.html_encoding import encoding_evidence
        content = body(group('one', 'Analista', '<a href="one.pdf">Edital</a>'))
        record = parse_sections_listing(content, SOURCE, URL)[0][0]
        receipt = {'url': URL, 'sha256': hashlib.sha256(content).hexdigest(), 'encoding_evidence': encoding_evidence(content)}
        self.assertEqual(section_projection(content, SOURCE, URL, {**record, 'listing_evidence': receipt})['sha256'], receipt['sha256'])
        for changed in (None, {**receipt, 'url': 'https://other.example.net/concursos'},
                        {**receipt, 'encoding_evidence': {**receipt['encoding_evidence'], 'sha256': '0' * 64}}):
            with self.subTest(receipt=changed), self.assertRaises(ValueError):
                section_projection(content, SOURCE, URL, {**record, 'listing_evidence': changed})

    def test_plain_archive_bytes_restore_the_retained_supported_charset(self):
        from collectors.html_encoding import encoding_evidence
        from collectors.http_cache import _ResponseBody
        raw = body(group('one', 'Analista', '<p>Publicação própria</p><a href="one.pdf">Edital</a>')).decode().encode('iso-8859-1')
        captured = _ResponseBody(raw, {'content_type': 'text/html; charset=iso-8859-1', 'sha256': hashlib.sha256(raw).hexdigest()})
        record = parse_sections_listing(captured, SOURCE, URL)[0][0]
        receipt = {'url': URL, 'sha256': hashlib.sha256(raw).hexdigest(), 'encoding_evidence': encoding_evidence(captured)}
        projection = section_projection(bytes(captured), SOURCE, URL, {**record, 'listing_evidence': receipt})
        self.assertIn('Publicação própria', projection['text'])
        self.assertEqual(projection['encoding_evidence'], receipt['encoding_evidence'])

    def test_control_rotation_preserves_digest_but_original_receipt_remains_byte_bound(self):
        content = body(group('one', 'Analista', '<a href="one.pdf">Edital</a>'))
        rotated = content.replace(b'head_one', b'head_other').replace(b'panel_one', b'panel_other')
        original, current = self.project(content), self.project(rotated)
        self.assertEqual(original['section']['semantic_digest'], current['section']['semantic_digest'])
        self.assertNotEqual(original['sha256'], current['sha256'])
        self.assertNotEqual(original['encoding_evidence']['sha256'], current['encoding_evidence']['sha256'])

    def test_content_beyond_excerpt_and_nonvolatile_attributes_change_semantic_input(self):
        content = body(group('one', 'Analista', '<p>' + 'x' * 6100 + '</p><a href="one.pdf">Edital</a>'))
        original = self.project(content)
        for current in (content.replace(b'one.pdf', b'two.pdf'), content.replace(b'>Edital<', b'>Retificacao<'),
                        content.replace(b'class="collapse"', b'class="collapse" data-purpose="changed"')):
            with self.subTest(content=current[-150:]):
                self.assertNotEqual(original['section']['semantic_digest'], self.project(current)['section']['semantic_digest'])

    def test_hidden_and_escaped_links_do_not_become_scoped_documents(self):
        content = body(group('one', 'Analista', '<p>Visível</p><div style="display:none">'
            '<a href="hidden.pdf">Edital</a></div>&lt;a href="escaped.pdf"&gt;Texto&lt;/a&gt;'))
        projection = self.project(content)
        self.assertEqual(projection['links'], [])
        self.assertNotIn('hidden.pdf', projection['text'])
        self.assertIn('escaped.pdf', projection['text'])

    def test_whole_hidden_panel_rejects_at_public_projection_boundary(self):
        original = body(group('one', 'Analista', '<a href="one.pdf">Edital</a>'))
        for attribute in ('hidden', 'aria-hidden="true"', 'style="display:none"', 'style="visibility:hidden"'):
            content = original.replace(b'class="collapse"', ('class="collapse" ' + attribute).encode())
            with self.subTest(attribute=attribute), self.assertRaisesRegex(ValueError, 'Archived section panel is hidden'):
                self.project(content)

    def test_standalone_authorization_projects_only_its_own_wrapper_without_identity(self):
        content = body('<div><h2>Novo concurso autorizado - 2026</h2><p><a href="act">Portaria</a></p></div>'
                       + group('one', 'Analista', '<a href="opening.pdf">Edital</a>'))
        rows, _ = parse_sections_listing(content, SOURCE, URL)
        record = next(row for row in rows if row['title'].startswith('Novo'))
        projection = section_projection(content, SOURCE, URL, record)
        self.assertEqual([item['literal'] for item in projection['links']], ['act'])
        self.assertIsNone(record['contest_metadata']['notice_id'])
        self.assertIsNone(record['published_at'])

    def test_original_captured_sections_project_the_exact_observed_panel_links(self):
        artifact = json.loads((Path(__file__).resolve().parents[2]
            / 'tests/fixtures/collectors/institution_sections_rendered.json').read_text())
        content = gzip.decompress(base64.b64decode(artifact['body']))
        rows, _ = parse_sections_listing(content, SOURCE, artifact['requested_url'])
        self.assertEqual(len(rows), 9)
        for row in rows:
            projection = section_projection(content, SOURCE, artifact['requested_url'], row)
            self.assertEqual(projection['sha256'], artifact['sha256'])
            self.assertEqual(projection['links'], [{'url': item['url'], 'literal': item['literal']}
                for item in row['observed_links']])

    def test_malformed_inputs_reject_without_whole_root_fallback(self):
        content = body(group('one', 'Analista', '<a href="one.pdf">Edital</a>'))
        for record in (None, {}, {'record_key': 'missing'}):
            with self.subTest(record=record), self.assertRaises(ValueError):
                section_projection(content, SOURCE, URL, record)
