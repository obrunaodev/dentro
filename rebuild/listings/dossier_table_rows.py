"""Verify separate raster lines inside one unresolved dossier OCR box."""
import io
from itertools import groupby
import math
import unicodedata

from PIL import Image

from rebuild.institutions.source import canonical, digest
from rebuild.listings.dossier_extraction_page import _context, _overlap
from rebuild.native.ocr import DPI, ocr_document_page, render_ocr_region
from rebuild.repair.scan_policy import decide as observe_ocr

_SCALE = 72 / DPI


def _detached_mark_gap(rows, start, end, body_start, body_end):
    if not (1 <= end - start <= 4 and 1 <= body_start - end <= 2 and body_end - body_start >= 8):
        return False
    mark = {x for row in rows[start:end] for x in row}
    if max(mark) - min(mark) + 1 > 2 * (end - start):
        return False
    # A detached accent belongs in the same crop only when the letter
    # directly underneath supplies ink at its horizontal position.
    body = {x for row in rows[body_start:body_start + 4] for x in row}
    return mark <= body


def _ink_bands(image, *, min_bands=2, max_bands=4, ink_threshold=160, detached_marks=False, min_gap=3):
    width, height = image.size
    pixels = image.load()
    rows = [tuple(x for x in range(width) if pixels[x, y] < ink_threshold) for y in range(height)]
    rules = [len(row) == width and width >= 24 for row in rows]
    if any(sum(group) > 3 for is_rule, group in groupby(rules) if is_rule):
        return None
    separated = [not row or rule for row, rule in zip(rows, rules)]
    if detached_marks:
        runs = [tuple(group) for _, group in groupby(range(height), key=separated.__getitem__)]
        for mark, gap, body in zip(runs, runs[1:], runs[2:]):
            if (not separated[mark[0]] and not any(rules[y] for y in gap)
                    and _detached_mark_gap(rows, mark[0], gap[0], body[0], body[-1] + 1)):
                separated[gap[0]:body[0]] = [False] * len(gap)
    bands, separators = [], []
    for is_separator, group in groupby(range(height), key=separated.__getitem__):
        run = tuple(group)
        offset, end = run[0], run[-1] + 1
        if is_separator:
            if bands and end < height:
                if end - offset < min_gap and not any(rules[offset:end]):
                    return None
                separators.append((offset, end, 'ruling' if any(rules[offset:end]) else 'whitespace'))
        else:
            if end - offset < 8:
                return None
            bands.append((offset, end))
    return (rows, bands, separators) if min_bands <= len(bands) <= max_bands else None


def _recognize_line(document, page, crop, dimensions, *, raw_line):
    candidate = ocr_document_page(document, page, crop, focused=True, raw_line=raw_line)
    runtime = {key: candidate[key] for key in ('tool_versions', 'configuration')}
    qualification = observe_ocr(candidate, _context(document), page, crop, runtime, native_dimensions=dimensions)
    receipt = runtime | {'crop': crop, 'render_sha256': candidate['render_sha256'],
                         'candidate_sha256': digest(canonical(candidate)), 'words': candidate['words']}
    if candidate['state'] != 'ocr_candidate' or qualification['geometry_word_orders']:
        return receipt, None
    return receipt, _line_tokens(candidate['words'])


def _line_tokens(words):
    tokens = [unicodedata.normalize('NFC', word['text'].strip()) for word in words]
    if (not 1 <= len(tokens) <= 24 or not any(char.isalnum() for token in tokens for char in token)
            or any(word['confidence'] < 50 or len(token.split()) != 1 or len(token.encode()) > 512
                   or any(ord(char) < 32 or char == '\ufffd' for char in token)
                   for token, word in zip(tokens, words))):
        return None
    return tokens


def _covers_ink(boxes, rows, band, origin):
    x0, y0 = origin
    # OCR coordinates are rounded to six decimal places on the same pixel grid.
    bounds = [[round(edge / _SCALE) for edge in box] for box in boxes]
    return all(any(left <= x + x0 < right and top <= y + y0 < bottom
                   for left, top, right, bottom in bounds)
               for y in range(*band) for x in rows[y])


def _word_geometry(first, second, band, origin, other):
    for left, right in zip(first, second):
        a, b = left['bbox'], right['bbox']
        intersection = [max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])]
        if not _overlap(a, b) or any(_overlap(box, item['bbox']) for box in (a, b) for item in other):
            return False
        area = (intersection[2] - intersection[0]) * (intersection[3] - intersection[1])
        if area < .75 * max((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in (a, b)):
            return False
        if any(round(box[1] / _SCALE) < origin[1] + band[0]
               or round(box[3] / _SCALE) > origin[1] + band[1] for box in (a, b)):
            return False
    return True


def _line_crop(rendering, band, rows):
    parent_left, top, parent_right, _ = rendering['crop_pixels']
    first, end = band
    left = max(0, min(row[0] for row in rows[first:end]) - 8)
    right = min(parent_right - parent_left, max(row[-1] for row in rows[first:end]) + 9)
    while first > max(0, band[0] - 4) and not rows[first - 1]:
        first -= 1
    while end < min(len(rows), band[1] + 4) and not rows[end]:
        end += 1
    # Interior pixel coordinates round outward to precisely the intended pixel band.
    crop = ((parent_left + left + .125) * _SCALE, (top + first + .125) * _SCALE,
            (parent_left + right - .125) * _SCALE, (top + end - .125) * _SCALE)
    return crop, (left, first, right, end)


def _certify_line(document, page, dimensions, rendering, raster, band, other):
    image, rows = raster
    crop, pixels = _line_crop(rendering, band, rows)
    expected = io.BytesIO()
    image.crop(pixels).save(expected, format='PNG')
    expected_sha256 = digest(expected.getvalue())
    focused, tokens = _recognize_line(document, page, crop, dimensions, raw_line=False)
    raw, raw_tokens = _recognize_line(document, page, crop, dimensions, raw_line=True)
    receipt = {'crop': crop, 'render_sha256': expected_sha256, 'focused': focused, 'raw_line': raw}
    if focused['render_sha256'] != expected_sha256 or raw['render_sha256'] != expected_sha256:
        return receipt | {'issue': 'row_render_differs'}
    if tokens is None or tokens != raw_tokens:
        return receipt | {'issue': 'row_readings_differ'}
    origin = rendering['crop_pixels'][:2]
    if not _word_geometry(focused['words'], raw['words'], band, origin, other):
        return receipt | {'issue': 'row_word_geometry_differs'}
    if not all(_covers_ink([word['bbox'] for word in candidate['words']], rows, band, origin)
               for candidate in (focused, raw)):
        return receipt | {'issue': 'row_contains_uncovered_ink'}
    return receipt | {'literal': ' '.join(tokens)}


def _interleaves(item, bands, rendering, order):
    x0, y0, x1, y1 = item['bbox']
    left, top, right, _ = rendering['crop_pixels']
    vertically_aligned = [index for index, (first, end) in enumerate(bands)
                          if y0 < (top + end) * _SCALE and y1 > (top + first) * _SCALE]
    return any(
        x0 >= right * _SCALE and (index != len(bands) - 1 or item['order'] < order)
        or x1 <= left * _SCALE and (index != 0 or item['order'] > order)
        for index in vertically_aligned
    )


def _clips_ink(rows, bands, width):
    if bands[0][0] == 0 or bands[-1][1] == len(rows):
        return 'row_ink_reaches_top_or_bottom'
    if any(0 in rows[y] or width - 1 in rows[y] for first, end in bands for y in range(first, end)):
        return 'row_ink_reaches_left_or_right'
    return None


def _inside_original_rows(rows, bands, rendering, bbox):
    x0, y0, x1, y1 = bbox
    left, top = rendering['crop_pixels'][:2]
    return all(any(y0 <= (top + y + .5) * _SCALE < y1
                   and any(x0 <= (left + x + .5) * _SCALE < x1 for x in rows[y])
                   for y in range(first, end)) for first, end in bands)


def certify_table_rows(document, page, regions, word, crop):
    """Return source-bound row evidence, or None when separate bands cannot be isolated."""
    x0, y0, x1, y1 = word['bbox']
    if not (11 <= y1 - y0 <= 68 and 4 <= x1 - x0 <= 160):
        return None
    png, rendering = render_ocr_region(document, page, crop)
    with Image.open(io.BytesIO(png)) as source:
        image = source.convert('RGB')
    result = _ink_bands(image.convert('L'))
    if result is None:
        return None
    rows, bands, separators = result
    if not _inside_original_rows(rows, bands, rendering, word['bbox']):
        return None
    receipt = {'crop': crop, 'render_sha256': digest(png), 'rendering': rendering, 'separators': separators}
    # Read only complete bands. Edge ink can be the clipped fragment of a neighboring word.
    if issue := _clips_ink(rows, bands, rendering['cropped_pixel_width']):
        return receipt | {'issue': issue}
    siblings = [item for item in regions['words'] if item['order'] != word['order']]
    if any(_interleaves(item, bands, rendering, word['order']) for item in siblings):
        return receipt | {'issue': 'row_replacement_would_interleave_existing_words'}
    other = [item for item in regions['native'] if _overlap(crop, item['bbox'])]
    other += [item for item in siblings if _overlap(crop, item['bbox'])]
    lines = [_certify_line(document, page, regions['dimensions'], rendering, (image, rows), band, other)
             for band in bands]
    receipt['lines'] = lines
    if all('literal' in line for line in lines):
        receipt['literal'] = '\n'.join(line['literal'] for line in lines)
    else:
        receipt['issue'] = 'one_or_more_rows_unresolved'
    return receipt
