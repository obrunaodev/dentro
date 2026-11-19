"""Exercise publisher-tagged exclusions and compare the exact changed pixels."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw
from pypdf import PdfReader

from rebuild.institutions.source import digest
from rebuild.listings.dossier_header_artifacts import _certify_rasters
from rebuild.listings.test_dossier_cell_glyph import _placed_pdf
from rebuild.native.dossier_header_artifact import _suppress
from rebuild.native.ocr import DPI

_MARK = b'/Artifact <</Type /Pagination /Subtype /Header>> BDC '
_DRAW = b'q 10 92 20 5 re W* n 20 0 0 5 10 92 cm /Asset Do Q'


def _png(image):
    with io.BytesIO() as output:
        image.save(output, format='PNG')
        return output.getvalue()


def _word(order, box, text):
    return {'order': order, 'bbox': [edge * 72 / DPI for edge in box], 'text': text}


class DossierHeaderArtifactTests(unittest.TestCase):
    def test_only_exact_top_pagination_image_draw_is_suppressed(self):
        image = Image.new('RGB', (10, 10), 'black')
        extra = b' 10 15 8 8 re f'
        with TemporaryDirectory() as directory:
            path, output = [Path(directory) / name for name in ('source.pdf', 'comparison.pdf')]
            raw = _placed_pdf(image, _MARK + _DRAW + b' EMC' + extra)
            path.write_bytes(raw)
            report = _suppress(path, 1, digest(raw), output)
            self.assertEqual(report['draws'][0]['placement'], [10., 3., 30., 8.])
            operations = PdfReader(output, strict=True).pages[0].get_contents().operations
            self.assertNotIn(b'Do', [operator for _, operator in operations])
            self.assertEqual(operations[-1][1], b'f')
            with self.assertRaisesRegex(ValueError, 'exact bounded PDF'):
                _suppress(path, 1, '0' * 64, output)

            for mark, draw in ((_MARK.replace(b'/Artifact', b'/Figure'), _DRAW),
                               (_MARK.replace(b'/Subtype /Header', b''), _DRAW),
                               (_MARK.replace(b'/Artifact', b'(/Artifact)'), _DRAW),
                               (_MARK, _DRAW.replace(b'20 5 re', b'19 5 re')),
                               (_MARK, _DRAW.replace(b'92', b'42'))):
                with self.subTest(mark=mark, draw=draw):
                    raw = _placed_pdf(image, mark + draw + b' EMC')
                    path.write_bytes(raw)
                    self.assertEqual(_suppress(path, 1, digest(raw), output), {})

    def test_comparison_requires_unchanged_surroundings_blank_background_and_whole_words(self):
        original = Image.new('RGB', (100, 150), 'white')
        draw = ImageDraw.Draw(original)
        draw.rectangle((29, 12, 45, 19), fill='black')
        draw.rectangle((51, 12, 68, 19), fill='black')
        native = _word(0, (70, 70, 80, 80), 'Published')
        readable = _word(1, (28, 12, 47, 20), 'Exact')
        held = _word(2, (50, 12, 70, 20), 'Unread')
        body = _word(3, (70, 82, 80, 92), 'Body')
        regions = {'native': [native], 'unread': [held], 'words': [readable, held, body]}
        draw.rectangle((70, 82, 79, 91), fill='black')
        comparison = original.copy()
        ImageDraw.Draw(comparison).rectangle((28, 8, 79, 23), fill='white')
        report = {'draws': [{'placement': [10, 3, 29, 8]}],
                  'source_page': 1, 'source_sha256': 'a' * 64, 'pypdf_version': '6'}
        source = _png(original)
        result = _certify_rasters(source, _png(comparison), report, regions, digest(source))
        self.assertEqual(result[0]['target_orders'], [2])
        self.assertEqual(result[0]['evidence']['source_words'], [readable, held])
        self.assertIsNone(result[0]['evidence']['literal'])
        for overlap in ({'native': [native, _word(1, (40, 12, 50, 20), 'Print')]},
                        {'words': [readable, held, _word(3, (75, 12, 90, 20), 'Crosses')]}):
            self.assertEqual(_certify_rasters(source, _png(comparison), report,
                                              regions | overlap, digest(source)), [])
        for point in ((38, 16), (82, 82)):
            changed = comparison.copy()
            changed.putpixel(point, (254, 255, 255))
            self.assertEqual(_certify_rasters(source, _png(changed), report, regions, digest(source)), [])
