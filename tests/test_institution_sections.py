"""Section grouping is independently bounded; it does not prove legal concurso identity or coverage."""
import base64
import gzip
import hashlib
import json
import unittest
from pathlib import Path

from backend.collectors.institution_sections import parse_sections_listing

URL = 'https://public.example.org/concursos'
CONFIG = {'mode': 'institution_sections', 'root': {'tag': 'div', 'class': 'main'}, 'purpose': {'tag': 'h1'},
          'group': {'tag': 'div', 'class': 'card'}, 'header': {'tag': 'div', 'class': 'card-header'},
          'control': {'tag': 'button'}, 'label': {'tag': 'span', 'class': 'text'},
          'panel': {'tag': 'div', 'class': 'collapse'}, 'standalone': {'tag': 'h2'}}


def parse(content, wrapped=True, url=URL):
    body = ('<div class="main"><h1>Concursos públicos</h1>' + content + '</div>').encode() if wrapped else content
    return parse_sections_listing(body, {'id': 'public-source', 'config': {'record_reader': CONFIG}}, url)


def group(key, label='Analista', content=None):
    if content is None:
        content = f'<a href="/{key}.pdf">Edital de abertura</a>'
    return (f'<div class="card"><div class="card-header" id="heading_{key}"><button aria-controls="panel_{key}" '
            f'data-target="#panel_{key}"><span class="text">{label}</span></button></div>'
            f'<div class="collapse" id="panel_{key}" aria-labelledby="heading_{key}">{content}</div></div>')


class InstitutionSectionsTest(unittest.TestCase):
    def captured(self):
        path = Path(__file__).parent / 'fixtures/collectors/institution_sections_rendered.json'
        artifact = json.loads(path.read_text())
        body = gzip.decompress(base64.b64decode(artifact['body']))
        self.assertEqual(len(body), artifact['bytes'])
        self.assertEqual(hashlib.sha256(body).hexdigest(), artifact['sha256'])
        return artifact, body

    def test_original_rendered_page_contains_nine_sections_not_nine_concursos(self):
        artifact, body = self.captured()
        records, metadata = parse(body, False, artifact['requested_url'])
        self.assertEqual(len(records), 9)
        receipt = metadata['section_receipt']
        self.assertEqual([row['semantic_path'] for row in receipt['groups']], artifact['expected_observed_section_paths'])
        self.assertEqual(receipt['observed_sections'], 9)
        self.assertIsNone(receipt['expected_edition_count'])
        self.assertFalse(receipt['institution_listing_complete'])
        self.assertEqual(metadata['exhaustion'], 'unknown')
        self.assertTrue(all(row['published_at'] is None and row['contest_metadata']['notice_id'] is None for row in records))
        self.assertEqual([row.get('observed_unresolved_controls') for row in receipt['groups'][:3]], [1, 1, 1])
        self.assertEqual([len(row['links']) for row in receipt['groups'][:3]], [10, 10, 10])
        self.assertTrue(all(row['document_ownership'] == 'unconfirmed' for row in receipt['groups']))

    def test_generated_control_ids_do_not_change_discovery_group_keys(self):
        artifact, body = self.captured()
        original, _ = parse(body, False, artifact['requested_url'])
        rotated, _ = parse(body.replace(b'accordion_', b'new_accordion_').replace(b'heading_', b'new_heading_'),
                           False, artifact['requested_url'])
        self.assertEqual([row['record_key'] for row in original], [row['record_key'] for row in rotated])

    def test_sibling_and_global_navigation_links_cannot_enter_another_panel(self):
        body = '<h3>Últimos concursos</h3><h4>2024</h4>' + group('one') + group('two', 'Técnico')
        body += '<nav><a href="/navigation.pdf">Menu</a></nav><a href="/outside.pdf">Outro</a>'
        records, _ = parse(body)
        self.assertEqual([{link['url'] for link in row['observed_links']} for row in records],
                         [{'https://public.example.org/one.pdf'}, {'https://public.example.org/two.pdf'}])

    def test_duplicate_semantic_paths_remain_unresolved_without_invented_ordinals(self):
        records, metadata = parse('<h4>2024</h4>' + group('one') + group('two'))
        self.assertEqual(records, [])
        self.assertEqual(metadata['unresolved_rows'], 2)
        self.assertEqual({row['reason'] for row in metadata['section_receipt']['groups']}, {'duplicate_section_path'})

    def test_nested_controlled_panels_are_unresolved_and_never_flattened(self):
        records, metadata = parse(group('outer', content=group('inner', 'Técnico')))
        self.assertEqual(records, [])
        self.assertEqual({row['reason'] for row in metadata['section_receipt']['groups']},
                         {'nested_controlled_section_unsupported'})

    def test_escaped_markup_stays_text_and_years_do_not_become_dates(self):
        content = '&lt;a href="https://public.example.org/phantom.pdf"&gt;Edital&lt;/a&gt;'
        records, _ = parse('<h4>2024</h4>' + group('one', content=content))
        self.assertEqual(records[0]['observed_links'], [])
        self.assertIsNone(records[0]['published_at'])
        self.assertIsNone(records[0]['contest_metadata']['notice_id'])
        self.assertIn('2024', records[0]['record_locator']['semantic_path'])

    def test_missing_foreign_or_duplicate_control_targets_do_not_prove_a_group(self):
        for content in (group('one').replace('aria-controls="panel_one"', 'aria-controls="foreign"'),
                        group('one').replace('aria-labelledby="heading_one"', 'aria-labelledby="foreign"'),
                        group('one') + group('one', 'Técnico')):
            with self.subTest(content=content):
                records, metadata = parse(content)
                self.assertEqual(records, [])
                self.assertGreater(metadata['unresolved_rows'], 0)

    def test_standalone_authorization_keeps_its_own_literal_source_only(self):
        content = ('<div><h2>Novo concurso autorizado - 2026</h2><p>Autorização: '
                   '<a href="/portaria">Portaria de autorização</a></p></div><a href="/outside">Outro</a>')
        records, metadata = parse(content)
        self.assertEqual([link['url'] for link in records[0]['observed_links']], ['https://public.example.org/portaria'])
        self.assertEqual(metadata['section_receipt']['groups'][0]['kind'], 'authorization_section')
        self.assertIsNone(records[0]['published_at'])
        self.assertIsNone(records[0]['institution'])

    def test_external_chrome_duplicate_ids_cannot_redirect_a_scoped_control(self):
        for duplicate in ('panel_one', 'heading_one'):
            body = ('<div class="main"><h1>Concursos públicos</h1>' + group('one')
                    + '</div><footer><div id="' + duplicate + '">Outside</div></footer>').encode()
            records, metadata = parse(body, False)
            self.assertEqual(records, [])
            self.assertEqual(metadata['section_receipt']['groups'][0]['reason'], 'section_control_target_unconfirmed')

    def test_unwrapped_authorization_cannot_borrow_the_whole_listing_scope(self):
        records, metadata = parse('<h2>Novo concurso autorizado - 2026</h2><a href="/outside.pdf">Outro</a>')
        self.assertEqual(records, [])
        self.assertEqual(metadata['section_receipt']['groups'][0]['reason'], 'standalone_section_scope_unconfirmed')

    def test_source_contract_is_validated_and_decoder_identity_is_retained(self):
        body = ('<div class="main"><h1>Concursos públicos</h1>' + group('one') + '</div>').encode()
        for source in (None, {}, {'id': 'source'}, {'id': 'source', 'config': []},
                       {'id': 'source', 'config': {'record_reader': []}}):
            with self.subTest(source=source), self.assertRaises(ValueError):
                parse_sections_listing(body, source, URL)
        records, _ = parse(group('one'))
        self.assertEqual(records[0]['html_decoding'], {'policy': 2, 'charset': 'utf-8', 'source': 'utf8_bytes'})
        self.assertIsNone(records[0]['contest_metadata']['notice_id'])
        self.assertIsNone(records[0]['contest_metadata']['lifecycle'])

    def test_unsafe_links_remain_explicitly_rejected_and_budgets_are_finite(self):
        records, _ = parse(group('one', content='<a href="javascript:alert(1)">Documento</a>'))
        self.assertEqual(records[0]['observed_links'][0]['relationship'], 'rejected_non_public_url')
        for content in (''.join(group(str(index), str(index)) for index in range(33)),
                        group('many', content=''.join(f'<a href="/{index}.pdf">Anexo</a>' for index in range(513)))):
            with self.assertRaises(ValueError):
                parse(content)
