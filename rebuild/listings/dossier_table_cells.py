"""Certify whole ruled cells against the raster recorded by dossier page OCR."""
import io
from itertools import groupby
import time

from PIL import Image

from rebuild.institutions.source import digest
from rebuild.listings.dossier_cell_line_ocr import CellLineOCR
from rebuild.listings.dossier_extraction_page import _overlap
from rebuild.listings.dossier_table_rows import _SCALE, _ink_bands
from rebuild.native.adapter import NativeExtractionError
from rebuild.native.ocr import render_ocr_region

_MAX_CELL_WIDTH = 720
_MAX_CELL_HEIGHT = 360
_MAX_RULE_WIDTH = 6
_RULE_DARK = 164
_RULE_SPILL = 2
_MAX_CELL_WORDS = 128
_MAX_CELL_CANDIDATES = 8


def _pixel_box(box):
    return tuple(round(edge / _SCALE) for edge in box)


def _rule_candidates(pixels, length, box, radius, *, vertical):
    start, low, end, high = box
    midpoint = (low + high) // 2
    first, last = max(low, midpoint - 8), min(high, midpoint + 8)
    if last - first < 8:
        return [], []
    lower, upper = max(1, end - radius), min(length - 1, start + radius)
    probes = range(lower, upper)
    hits = (all(pixels[position, sample] < _RULE_DARK if vertical else pixels[sample, position] < _RULE_DARK
                for sample in range(first, last)) for position in probes)
    before, after = [], []
    for dark, group in groupby(zip(probes, hits), key=lambda reading: reading[1]):
        run = [position for position, _ in group]
        if not dark or len(run) > _MAX_RULE_WIDTH or lower in run or upper - 1 in run:
            continue
        band = run[0], run[-1] + 1
        if band[1] <= start + _RULE_SPILL:
            before.append(band)
        if band[0] >= end - _RULE_SPILL:
            after.append(band)
    return before[-6:], after[:6]


def _ruled_cell(image, bbox, *, max_width=_MAX_CELL_WIDTH, max_height=_MAX_CELL_HEIGHT):
    pixels = image.load()
    x0, y0, x1, y1 = _pixel_box(bbox)
    left, right = _rule_candidates(pixels, image.width, (x0, y0, x1, y1), max_width, vertical=True)
    top, bottom = _rule_candidates(pixels, image.height, (y0, x0, y1, x1), max_height, vertical=False)
    frames = []
    for west in left:
        for east in right:
            if not 32 <= east[0] - west[1] <= max_width:
                continue
            for north in top:
                for south in bottom:
                    if not 18 <= south[0] - north[1] <= max_height:
                        continue
                    frame = west, north, east, south
                    if _closed_frame(pixels, frame):
                        frames.append(frame)
    if not frames:
        return None
    frame = min(frames, key=_frame_area)
    if any(not _contains(_outer_frame(outer), _outer_frame(frame)) for outer in frames):
        return None
    return frame


def _closed_frame(pixels, frame):
    west, north, east, south = frame
    # A side can have an antialiased corner. Require a dark uninterrupted path
    # through the inside and into at least one track of each intersecting rule.
    return (all(any(all(pixels[x, y] < _RULE_DARK for y in range(north[1] - 1, south[0] + 1))
                    for x in range(*band)) for band in (west, east))
            and all(any(all(pixels[x, y] < _RULE_DARK for x in range(west[1] - 1, east[0] + 1))
                        for y in range(*band)) for band in (north, south)))


def _outer_frame(frame):
    west, north, east, south = frame
    return west[0], north[0], east[1], south[1]


def _frame_area(frame):
    x0, y0, x1, y1 = _outer_frame(frame)
    return (x1 - x0) * (y1 - y0)


def _contains(outer, inner):
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def _interior(frame):
    west, north, east, south = frame
    return west[1], north[1], east[0], south[0]


def _covered_orders(regions, frame, target):
    inner, outer = _interior(frame), _outer_frame(frame)
    affected = [word for word in regions['words'] if _overlap(inner, _pixel_box(word['bbox']))]
    if (not affected or len(affected) > _MAX_CELL_WORDS or target['order'] not in {word['order'] for word in affected}
            or any(not _contains(outer, _pixel_box(word['bbox'])) for word in affected)
            or any(_overlap(inner, _pixel_box(word['bbox'])) for word in regions['native'])):
        return None
    indices = {word['order']: index for index, word in enumerate(regions['words'])}
    first, last = (indices[affected[i]['order']] for i in (0, -1))
    if last - first + 1 != len(affected):
        return None
    return affected


def _line_raster(image, frame):
    inner = _interior(frame)
    rgb = image.crop(inner)
    result = _ink_bands(rgb.convert('L'), max_bands=12)
    if result is None:
        return rgb, None
    rows, bands, separators = result
    if (any(kind != 'whitespace' for _, _, kind in separators)
            or any(0 in row or rgb.width - 1 in row for row in rows)):
        return rgb, None
    return rgb, (rows, bands, separators)


def _horizontal_crosses_rule(image, frame, rows):
    x0, _, _, _ = _interior(frame)
    _, north, _, south = frame
    for row, y in ((rows[0], north[0] - 1), (rows[-1], south[1])):
        if any(min(image.getpixel((x0 + x + dx, y))) < 160 for x in row for dx in (-1, 0, 1)):
            return True
    return False


def _order_evidence(words, affected, frame):
    inner = _interior(frame)
    start, end = affected[0]['order'], affected[-1]['order']
    before, after, aligned, conflicts = None, None, [], []
    for word in words:
        order = word['order']
        if start <= order <= end:
            continue
        box = _pixel_box(word['bbox'])
        aligned_vertically = box[1] < inner[3] and box[3] > inner[1]
        aligned_horizontally = box[0] < inner[2] and box[2] > inner[0]
        if aligned_vertically:
            aligned.append(word)
        if (aligned_vertically and not (box[2] <= inner[0] if order < start else box[0] >= inner[2])
                or aligned_horizontally and not (box[3] <= inner[1] if order < start else box[1] >= inner[3])):
            conflicts.append(word)
        if order < start:
            before = word
        elif after is None:
            after = word
    return {'before': before, 'after': after, 'aligned': aligned, 'conflicts': conflicts}


def _word_ink(rows, origin, words):
    left, top = origin
    for word in words:
        x0, y0, x1, y1 = _pixel_box(word['bbox'])
        if not any(x0 <= left + x < x1 for y in range(max(0, y0 - top), min(len(rows), y1 - top))
                   for x in rows[y]):
            return False
    return True


class TableCellRaster:
    """Prepare one raster and reuse its candidate cells across one page replay."""

    def __init__(self, document, page, regions, source_render_sha256, *,
                 deadline=None, independent=False, exact_glyphs=False, raw_numbers=False):
        self.regions = regions
        self.deadline = min(time.monotonic() + 75, deadline) if deadline is not None else time.monotonic() + 75
        png, _ = render_ocr_region(document, page, None)
        self.render_sha256 = digest(png)
        if self.render_sha256 != source_render_sha256:
            raise ValueError('Table cell raster differs from the exact OCR checkpoint')
        with Image.open(io.BytesIO(png)) as image:
            self.image = image.convert('RGB')
        self.gray = self.image.convert('L')
        self.cells = {}
        self.layouts = {}
        self.ocr = None
        self.independent = independent
        self.glyph_source = (document, page) if exact_glyphs else None
        self.glyph_probe = None
        self.raw_number_source = (document, page) if raw_numbers else None

    def certify(self, word):
        """Return a source-bound cell observation containing the original word."""
        frame = _ruled_cell(self.gray, word['bbox'])
        if frame is None:
            return {'issue': 'closed_table_cell_not_found', 'source_render_sha256': self.render_sha256}
        if frame not in self.cells:
            if len(self.cells) >= _MAX_CELL_CANDIDATES:
                return {'issue': 'cell_candidate_budget_reached', 'source_render_sha256': self.render_sha256}
            self.cells[frame] = self._certify_frame(frame, word)
        return self.cells[frame]

    def certify_layout(self, word):
        """Reconstruct a bounded span of cells from exact page pixels and source order."""
        from rebuild.listings.dossier_table_layout import certify_layout

        return certify_layout(self, word)

    def _recognize(self, rgb, rows, bands, inner):
        if self.ocr is None:
            self.ocr = CellLineOCR(self.deadline, independent=self.independent)
        return self.ocr.certify(rgb, rows, bands, origin=inner[:2])

    def _certify_frame(self, frame, target):
        inner = _interior(frame)
        receipt = {'source_render_sha256': self.render_sha256, 'rules_pixels': frame, 'interior_pixels': inner}
        affected = _covered_orders(self.regions, frame, target)
        if affected is None:
            return receipt | {'issue': 'cell_source_words_cross_bounds_or_interleave'}
        neighbors = _order_evidence(self.regions['words'], affected, frame)
        receipt |= {'source_words': affected, 'neighboring_words': neighbors}
        rgb, result = _line_raster(self.image, frame)
        if result is None:
            return receipt | {'issue': 'cell_lines_not_separated_or_ink_reaches_sides'}
        rows, bands, separators = result
        if _horizontal_crosses_rule(self.image, frame, rows):
            return receipt | {'issue': 'cell_ink_crosses_horizontal_rule'}
        if not _word_ink(rows, inner[:2], affected):
            return receipt | {'issue': 'cell_source_word_has_no_ink'}
        with io.BytesIO() as raster:
            rgb.save(raster, format='PNG')
            receipt['render_sha256'] = digest(raster.getvalue())
        receipt['separators'] = separators
        if neighbors['conflicts']:
            return receipt | {'issue': 'cell_neighbors_require_reading_order_revalidation'}
        try:
            receipt |= self._recognize(rgb, rows, bands, inner)
        except (NativeExtractionError, OSError) as error:
            return receipt | {'issue': 'cell_ocr_observation_unavailable', 'detail': str(error)[:240]}
        lines = receipt['lines']
        if any('literal' not in line for line in lines):
            return receipt | {'issue': 'one_or_more_cell_lines_unresolved'}
        literal = '\n'.join(line['literal'] for line in lines)
        if _numeric_tokens(word['text'] for word in affected) != _numeric_tokens(literal.split()):
            return self._numeric_difference(receipt, frame, affected, literal)
        return receipt | {'literal': literal}

    def _numeric_difference(self, receipt, frame, affected, literal):
        if self.glyph_source is not None:
            from rebuild.listings.dossier_cell_glyph import CellGlyphProbe

            try:
                if self.glyph_probe is None:
                    self.glyph_probe = CellGlyphProbe(*self.glyph_source, self.image, self.ocr)
                proof = self.glyph_probe.certify(frame, affected, literal, receipt['lines'])
            except (OSError, ValueError) as error:
                proof = {'issue': 'raw_glyph_proof_unavailable', 'detail': str(error)[:240]}
            receipt['glyph_proof'] = proof
            if proof.get('literal') == 'o':
                return receipt | {'literal': literal}
        return receipt | {'issue': 'cell_numeric_tokens_changed', 'proposed_literal': literal}


def _numeric_tokens(tokens):
    return [token for token in tokens if any(char.isdecimal() for char in token)]
