"""Recover a misread two-digit cell from complete original image samples."""
import re

from PIL import Image

from rebuild.institutions.source import digest
from rebuild.listings.dossier_cell_line_ocr import _covers_line
from rebuild.listings.dossier_glyph_pixels import EmbeddedGlyphs, _components, glyph_receipt
from rebuild.listings.dossier_table_rows import _SCALE
from rebuild.native.dossier_glyph_asset import read_glyph_asset
from rebuild.native.rapid_line import observe_line

_CONFUSABLES = str.maketrans({'o': '0', 'O': '0', 'l': '1', 'I': '1'})
_WHITE = (255, 255, 255)
_MAX_CELL_SAMPLES = 32768


def _strip(image, glyphs, outer, inner, axis, end, rule):
    index = axis + 2 if end else axis
    if outer[index] == inner[index]:
        return True, None
    strip = list(outer)
    strip[axis if end else axis + 2] = inner[index]
    band = image.crop(tuple(strip)).getextrema()
    if band == ((255, 255),) * 3:
        return True, None
    start, finish = (glyphs.to_points(strip)[i] / _SCALE for i in (axis, axis + 2))
    ruled = all(low == high < 164 for low, high in band) and start < rule[1] and finish > rule[0]
    return ruled, tuple(strip)


def _cell_samples(glyphs, bounds, frame):
    point_box = tuple(edge * _SCALE for edge in bounds)
    outer = glyphs.to_pixels(point_box)
    left, top, right, bottom = outer
    mapped = glyphs.to_points(outer)
    inner = (left + (mapped[0] < point_box[0]), top + (mapped[1] < point_box[1]),
             right - (mapped[2] > point_box[2]), bottom - (mapped[3] > point_box[3]))
    if not (0 <= left < right <= glyphs.image.width and 0 <= top < bottom <= glyphs.image.height
            and inner[0] < inner[2] and inner[1] < inner[3]):
        return None
    outer_sides = (left, inner[1], right, inner[3])
    west, north, east, south = frame
    checks = [(outer, 1, False, north), (outer, 1, True, south),
              (outer_sides, 0, False, west), (outer_sides, 0, True, east)]
    strips = [_strip(glyphs.image, glyphs, extent, inner, axis, end, rule)
              for extent, axis, end, rule in checks]
    if all(ok for ok, _ in strips):
        return inner, [strip for _, strip in strips if strip]


def _source_crop(glyphs, cell, word):
    if (cell[2] - cell[0]) * (cell[3] - cell[1]) > _MAX_CELL_SAMPLES:
        return None
    rgb = glyphs.image.crop(cell)
    samples = rgb.load()
    mask = Image.new('L', rgb.size)
    mask.putdata([255 if samples[x, y] != _WHITE else 0
                  for y in range(rgb.height) for x in range(rgb.width)])
    boxes = sorted(_components(mask))
    if len(boxes) != 2 or boxes[0][2] >= boxes[1][0] or boxes[0][1::2] != boxes[1][1::2]:
        return None
    left, top = cell[:2]
    boxes = [(x0 + left, y0 + top, x1 + left, y1 + top) for x0, y0, x1, y1 in boxes]
    glyphs_found = [glyphs.isolated(box) for box in boxes]
    if any(glyph is None or glyph[0] != box for glyph, box in zip(glyphs_found, boxes)):
        return None
    x0, y0, x1, y1 = word['bbox']
    ink = boxes[0][0], boxes[0][1], boxes[1][2], boxes[0][3]
    a, b, c, d = glyphs.to_points(ink)
    if not (x0 - _SCALE <= a < c <= x1 + _SCALE and y0 - _SCALE <= b < d <= y1 + _SCALE):
        return None
    guard = ink[0] - 4, ink[1] - 4, ink[2] + 4, ink[3] + 4
    if not (cell[0] <= guard[0] and cell[1] <= guard[1] and guard[2] <= cell[2] and guard[3] <= cell[3]):
        return None
    return guard, glyphs_found


def _ocr_agrees(ocr, image, guard, expected):
    gray = image.convert('L')
    pixels = image.load()
    rows = [tuple(x for x in range(image.width) if pixels[x, y] != _WHITE) for y in range(image.height)]
    readings = [ocr._observe(gray, guard[:2], (7, scale, 12, 0)) for scale in (2, 3, 4)]
    if any(item['issues'] or len(item['words']) != 1 or item['words'][0]['text'] != expected
           or item['words'][0]['confidence'] < 70
           or not _covers_line(item['words'], rows, (0, image.height), guard) for item in readings):
        return None
    rapid = observe_line(image, ocr.deadline)
    observations = rapid['observations']
    if (len(observations) != 3 or len({item['input_sha256'] for item in observations}) != 3
            or any(item['literal'] != expected or len(item['glyph_scores']) != len(expected)
                   or min(item['glyph_scores']) < .99 for item in observations)):
        return None
    return {'tesseract': readings, 'independent': rapid}


def certify_embedded_number(document, page, ocr, word, bounds, frame):
    """Prove an OCR-confusable source token using all ink in its exact embedded cell."""
    if not re.fullmatch(r'[oOlI]{2}', word['text']):
        return None
    literal = word['text'].translate(_CONFUSABLES)
    image, asset = read_glyph_asset(document, page, deadline=ocr.deadline)
    glyphs = EmbeddedGlyphs(image, asset['placement'])
    samples = _cell_samples(glyphs, bounds, frame)
    if samples is None:
        return None
    cell, rules = samples
    crop = _source_crop(glyphs, cell, word)
    if crop is None:
        return None
    guard, components = crop
    source = image.crop(guard)
    recognition = _ocr_agrees(ocr, source, guard, literal)
    if recognition:
        return recognition | {'literal': literal, 'embedded_asset': asset, 'original_word': word,
                              'interior_samples': cell, 'excluded_rule_samples': rules, 'crop_samples': guard,
                              'crop_rgb_sha256': digest(source.tobytes()),
                              'components': [glyph_receipt(component) for component in components]}
