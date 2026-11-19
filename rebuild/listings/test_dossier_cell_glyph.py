"""Exercise exact embedded-image placement, isolation, and numeric controls."""
from hashlib import sha256
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from rebuild.listings.dossier_cell_glyph import _control_decision
from rebuild.listings.dossier_glyph_pixels import EmbeddedGlyphs
from rebuild.native.dossier_glyph_asset import _read


def _placed_pdf(raster, operations):
    pdf = PdfWriter()
    page = pdf.add_blank_page(width=100, height=100)
    image = DecodedStreamObject()
    image.set_data(raster.tobytes())
    image.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Image'),
                  NameObject('/Width'): NumberObject(raster.width), NameObject('/Height'): NumberObject(raster.height),
                  NameObject('/ColorSpace'): NameObject('/DeviceRGB'), NameObject('/BitsPerComponent'): NumberObject(8)})
    page['/Resources'][NameObject('/XObject')] = DictionaryObject(
        {NameObject('/Asset'): pdf._add_object(image.flate_encode())})
    commands = DecodedStreamObject()
    commands.set_data(operations)
    page[NameObject('/Contents')] = pdf._add_object(commands)
    output = io.BytesIO()
    pdf.write(output)
    return output.getvalue()


class DossierCellGlyphTests(unittest.TestCase):
    def test_exact_final_opaque_raster_is_required(self):
        raster = Image.new('RGB', (10, 10), '#112234')
        draw = b'q 15 20 50 60 re W n 50 0 0 60 15 20 cm /Asset Do Q'
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'source.pdf'
            raw = _placed_pdf(raster, draw)
            path.write_bytes(raw)
            asset = _read(path, 1, sha256(raw).hexdigest())
            self.assertEqual(asset['matrix'], (50., 0., 0., 60., 15., 20.))
            self.assertEqual(asset['placement'], [15., 20., 65., 80.])
            self.assertEqual(asset['rgb_sha256'], sha256(raster.tobytes()).hexdigest())
            for corrupted in (draw + b' 20 30 2 2 re f', draw.replace(b'50 60 re', b'45 60 re'),
                              b'1 0 0 1 1 0 cm ' + draw, b'/OC /Layer BDC ' + draw + b' EMC'):
                raw = _placed_pdf(raster, corrupted)
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    _read(path, 1, sha256(raw).hexdigest())

    def test_final_even_odd_clip_rejects_a_path_left_by_restored_graphics_state(self):
        raster = Image.new('RGB', (10, 10), '#112234')
        draw = b'q 15 20 50 60 re W* n 50 0 0 60 15 20 cm /Asset Do Q'
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'source.pdf'
            unfinished = _placed_pdf(raster, b'q 25 30 10 10 re Q ' + draw)
            path.write_bytes(unfinished)
            with self.assertRaisesRegex(ValueError, 'unfinished path'):
                _read(path, 1, sha256(unfinished).hexdigest())
            for end in (b'S', b's', b'f', b'F', b'f*', b'B', b'B*', b'b', b'b*', b'n'):
                with self.subTest(end=end):
                    complete = _placed_pdf(raster, b'q 25 30 10 10 re ' + end + b' Q ' + draw)
                    path.write_bytes(complete)
                    self.assertEqual(_read(path, 1, sha256(complete).hexdigest())['placement'],
                                     [15., 20., 65., 80.])

    def test_final_draw_rejects_pending_clip_and_unsupported_text_state(self):
        raster = Image.new('RGB', (10, 10), '#112234')
        draw = b'q 15 20 50 60 re W* n 50 0 0 60 15 20 cm /Asset Do Q'
        cases = (
            (b'q 25 30 10 10 re W* Q n ', 'clipping path'),
            (b'BT 7 Tr (A) Tj ET ', 'text rendering mode'),
            (b'BT 1.5 Tr ET ', 'text rendering mode'),
            (b'BT ', 'Unbalanced text object'),
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'source.pdf'
            for prefix, issue in cases:
                with self.subTest(prefix=prefix):
                    raw = _placed_pdf(raster, prefix + draw)
                    path.write_bytes(raw)
                    with self.assertRaisesRegex(ValueError, issue):
                        _read(path, 1, sha256(raw).hexdigest())

    def test_guarded_glyph_matches_exactly_twice_and_rejects_clipping(self):
        raster = Image.new('RGB', (90, 50), 'white')
        draw = ImageDraw.Draw(raster)
        for x in (12, 32, 52):
            draw.rectangle((x, 14, x + 5, 19), outline='black')
        image = EmbeddedGlyphs(raster, (10, 5, 100, 55))
        box = image.to_pixels((21, 18, 29, 26))
        glyph = image.isolated(box)
        self.assertEqual(glyph[0], (12, 14, 18, 20))
        self.assertEqual(image.exact_matches(glyph), [(12, 14, 18, 20), (32, 14, 38, 20), (52, 14, 58, 20)])
        self.assertIsNone(image.isolated((13, 13, 19, 21)))
        self.assertTrue(image.same_original_glyph((22, 19, 27, 25), glyph))
        self.assertFalse(image.same_original_glyph((42, 19, 47, 25), glyph))

    def test_matching_digit_shape_blocks_even_with_a_distinct_control(self):
        controls = [{'matches_target_shape': False}, {'matches_target_shape': True}]
        self.assertEqual(_control_decision(controls), {'issue': 'digit_and_letter_shapes_are_ambiguous'})
        self.assertEqual(_control_decision([]), {'issue': 'digit_shape_control_unresolved'})
        self.assertEqual(_control_decision(controls[:1]), {'literal': 'o'})

    def test_terminal_zero_is_only_a_control_when_the_whole_component_is_isolated(self):
        raster = Image.new('RGB', (40, 30), 'white')
        draw = ImageDraw.Draw(raster)
        draw.line((8, 10, 8, 18), fill='black')
        draw.rectangle((13, 10, 17, 18), outline='black')
        image = EmbeddedGlyphs(raster, (0, 0, 40, 30))
        self.assertEqual(image.terminal_digit((7, 9, 19, 20))[0], (13, 10, 18, 19))
        draw.line((8, 14, 13, 14), fill='black')
        joined = EmbeddedGlyphs(raster, (0, 0, 40, 30))
        self.assertIsNone(joined.terminal_digit((7, 9, 19, 20)))
