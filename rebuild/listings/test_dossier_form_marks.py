import io
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from rebuild.institutions.source import digest
from rebuild.listings.dossier_form_marks import certify_page_marks, observe_form_marks
from rebuild.native.ocr import DPI


def _word(order, box, text):
    return {'order': order, 'bbox': [edge * 72 / DPI for edge in box], 'text': text}


def _png(image):
    with io.BytesIO() as out:
        image.save(out, format='PNG')
        return out.getvalue()


class DossierFormMarkTests(unittest.TestCase):
    def test_horizontal_rules_need_distinct_peers_and_preserve_field_separation(self):
        image = Image.new('L', (200, 250), 255)
        draw = ImageDraw.Draw(image)
        words = []
        for order, y in enumerate((40, 90, 140, 190)):
            draw.line((55, y, 95, y), fill=170)
            words.append(_word(order, (70, y, 80, y + 1), '_'))
        draw.line((82, 182, 82, 190), fill=120)
        png = _png(image)
        proof = observe_form_marks(png, digest(png), words)
        self.assertEqual([item['order'] for item in proof['candidates']], [0, 1, 2])
        self.assertEqual(proof['candidates'][0]['proposed_separator'], '_')
        self.assertEqual(proof['candidates'][0]['peer_orders'], [1, 2])
        self.assertEqual(observe_form_marks(png, digest(png), words[:1])['candidates'], [])
        duplicate = words[1] | {'order': 5}
        self.assertEqual(observe_form_marks(png, digest(png), [*words[:2], duplicate])['candidates'], [])

    def test_faint_slash_is_a_literal_candidate_and_adjacent_ink_is_held(self):
        image = Image.new('L', (200, 250), 255)
        draw = ImageDraw.Draw(image)
        words = []
        for order, y in enumerate((40, 90, 140, 190)):
            draw.line((83, y, 78, y + 16), fill=185)
            words.append(_word(order, (77, y, 85, y + 17), '/'))
        draw.point((76, 204), fill=130)
        png = _png(image)
        proof = observe_form_marks(png, digest(png), words)
        self.assertEqual([item['order'] for item in proof['candidates']], [0, 1, 2])
        self.assertEqual(proof['candidates'][0]['proposed_separator'], '/')
        self.assertEqual(proof['candidates'][0]['component_pixels'], (78, 40, 84, 57))

    def test_rejects_stale_raster_and_duplicate_source_order(self):
        png = _png(Image.new('L', (200, 250), 255))
        word = _word(0, (70, 40, 80, 41), '_')
        with self.assertRaisesRegex(ValueError, 'differs'):
            observe_form_marks(png, '0' * 64, [word])
        with self.assertRaisesRegex(ValueError, 'Repeated'):
            observe_form_marks(png, digest(png), [word, word])

    def test_integrated_form_proof_retains_slashes_and_holds_shared_ink(self):
        image = Image.new('L', (200, 250), 255)
        draw = ImageDraw.Draw(image)
        words = []
        for order, y in enumerate((40, 90, 140)):
            draw.line((55, y, 95, y), fill=170)
            draw.line((123, y, 118, y + 16), fill=185)
            words.extend((_word(order * 2, (70, y, 80, y + 1), '_'),
                          _word(order * 2 + 1, (117, y, 125, y + 17), '/')))
        png = _png(image)
        document = Mock(page_count=1)
        regions = {'words': words, 'unread': words, 'native': []}
        with patch('rebuild.listings.dossier_form_marks.render_ocr_region', return_value=(png, {})):
            proofs = certify_page_marks(document, 1, regions, digest(png))
            self.assertEqual({order: proof['literal'] for order, proof in proofs.items()},
                             {0: '_', 1: '/', 2: '_', 3: '/', 4: '_', 5: '/'})
            shared = _word(6, (60, 40, 65, 42), 'X')
            proofs = certify_page_marks(document, 1, regions | {'words': [*words, shared]}, digest(png))
            self.assertEqual(set(proofs), {1, 3, 5})

    def test_lexical_punctuation_is_not_consumed_as_a_horizontal_rule(self):
        image = Image.new('L', (200, 250), 255)
        draw = ImageDraw.Draw(image)
        words = []
        for order, y in enumerate((40, 90, 140)):
            draw.line((55, y, 95, y), fill=170)
            words.append(_word(order, (70, y, 80, y + 1), '-'))
        png = _png(image)
        self.assertEqual(observe_form_marks(png, digest(png), words)['candidates'], [])

    def test_clipped_dash_requires_repeated_date_field_geometry(self):
        image = Image.new('L', (220, 250), 255)
        draw = ImageDraw.Draw(image)
        words = []
        for order, y in enumerate((40, 90, 140, 190)):
            draw.line((55, y + 20, 94, y + 20), fill=170)
            draw.line((99, y, 94, y + 16), fill=185)
            if order < 3:
                draw.line((101, y + 20, 135, y + 20), fill=170)
            words.extend((_word(order * 2, (65, y, 75, y + 23), '—'),
                          _word(order * 2 + 1, (93, y, 101, y + 17), '/')))
        png = _png(image)
        candidates = observe_form_marks(png, digest(png), words)['candidates']
        rules = {item['order']: item for item in candidates if item['shape'] == 'horizontal_rule'}
        self.assertEqual(set(rules), {0, 2, 4})
        self.assertEqual(rules[0]['proposed_separator'], '_')
        self.assertEqual(rules[0]['field_slash_order'], 1)
        self.assertEqual(rules[0]['field_rule_baseline_pixels'], (102, 60, 118, 61))
        self.assertEqual(rules[0]['peer_orders'], [2, 4])

    def test_source_page_words_can_witness_held_slash_and_normalize_whitespace(self):
        image = Image.new('L', (200, 250), 255)
        draw = ImageDraw.Draw(image)
        words = []
        for order, y in enumerate((40, 90, 140)):
            draw.line((83, y, 78, y + 16), fill=185)
            words.append(_word(order, (77, y, 85, y + 17), ' /' if not order else '/'))
        png = _png(image)
        document = Mock(page_count=1)
        regions = {'words': words, 'unread': words[:1], 'native': []}
        with patch('rebuild.listings.dossier_form_marks.render_ocr_region', return_value=(png, {})):
            proofs = certify_page_marks(document, 1, regions, digest(png))
            self.assertEqual(set(proofs), {0})
            self.assertEqual(proofs[0]['literal'], '/')
            self.assertEqual(proofs[0]['peer_orders'], [1, 2])
            shared = _word(3, (77, 90, 85, 107), 'X')
            held = regions | {'words': [*words, shared]}
            self.assertEqual(certify_page_marks(document, 1, held, digest(png)), {})

    def test_header_retains_literal_only_with_exact_isolated_visible_native_peer(self):
        image = Image.new('RGB', (200, 300), 'white')
        draw = ImageDraw.Draw(image)
        draw.rectangle((44, 22, 75, 33), fill='black')
        draw.rectangle((80, 22, 86, 33), fill='blue')
        png = _png(image)
        word = _word(0, (42, 21, 88, 35), 'Marca')
        regions = {'words': [word], 'unread': [word], 'native': []}
        document = Mock(page_count=2, document_sha256='a' * 64, version='1.0')
        candidate = {'format_version': 1, 'document_sha256': document.document_sha256,
                     'page': 2, 'page_count': 2, 'width': 72., 'height': 108., 'units': 'pt',
                     'method': {'name': 'poppler-bbox-layout', 'version': document.version},
                     'words': [word], 'issues': [], 'state': 'native_candidate'}
        document.extract.return_value = candidate
        render_path = 'rebuild.listings.dossier_form_marks.render_ocr_region'
        with patch(render_path, side_effect=[(png, {}), (png, {})]):
            proof = certify_page_marks(document, 1, regions, digest(png))[0]
        self.assertEqual(proof['literal'], 'Marca')
        self.assertEqual(proof['witness_page'], 2)
        self.assertEqual(proof['witness_render_sha256'], digest(png))

        draw.point((44, 22), fill='white')
        with patch(render_path, side_effect=[(png, {}), (_png(image), {})]):
            self.assertEqual(certify_page_marks(document, 1, regions, digest(png)), {})

        document.extract.return_value = candidate | {'words': [word | {'text': 'Outra'}]}
        with patch(render_path, return_value=(png, {})) as renderer:
            self.assertEqual(certify_page_marks(document, 1, regions, digest(png)), {})
            self.assertEqual(renderer.call_count, 1)

        draw.point((44, 17), fill=(254, 255, 255))
        clipped = _png(image)
        document.extract.return_value = candidate
        with patch(render_path, return_value=(clipped, {})) as renderer:
            self.assertEqual(certify_page_marks(document, 1, regions, digest(clipped)), {})
            self.assertEqual(renderer.call_count, 1)


if __name__ == '__main__':
    unittest.main()
