"""Validate repeated form marks and readable header graphics on the source PDF."""
import io
import math
import re
import time
import unicodedata

from PIL import Image, ImageChops

from rebuild.extraction.validation import decide
from rebuild.institutions.source import canonical, digest
from rebuild.native.ocr import DPI, MAX_PIXELS, MAX_PNG_BYTES, render_ocr_region

_SCALE = 72 / DPI
_THRESHOLD = 195
_MAX_WORDS = 64
_MAX_HEADER_PEERS = 4


def _geometry(word, size):
    box = word['bbox']
    if (not isinstance(box, (tuple, list)) or len(box) != 4
            or any(type(edge) not in (int, float) or not math.isfinite(edge) for edge in box)
            or type(word['order']) is not int or not isinstance(word['text'], str)):
        raise ValueError('Invalid form-mark source word')
    x0, y0, x1, y1 = (round(edge / _SCALE) for edge in box)
    if not 0 <= x0 < x1 <= size[0] or not 0 <= y0 < y1 <= size[1]:
        raise ValueError('Form-mark source word exceeds page geometry')
    return x0, y0, x1, y1


def _component(image, box):
    x0, y0, x1, y1 = box
    left, top, right, bottom = x0 - 40, y0 - 10, x1 + 40, y1 + 10
    if left < 0 or top < 0 or right > image.width or bottom > image.height:
        return None
    pixels = image.load()
    ink = {(x, y) for x in range(left, right) for y in range(top, bottom) if pixels[x, y] < _THRESHOLD}
    seeds = {point for point in ink if x0 <= point[0] < x1 and y0 <= point[1] < y1}
    if not seeds:
        return None
    stack = [next(iter(seeds))]
    part = set(stack)
    ink.difference_update(part)
    while stack:
        x, y = stack.pop()
        nearby = {(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)} & ink
        ink.difference_update(nearby)
        part.update(nearby)
        stack.extend(nearby)
    if seeds - part:
        return None
    xs, ys = zip(*part)
    bounds = min(xs), min(ys), max(xs) + 1, max(ys) + 1
    x0, y0, x1, y1 = bounds
    if (x0 <= left + 2 or y0 <= top + 2 or x1 >= right - 2 or y1 >= bottom - 2
            or any(x0 - 2 <= x < x1 + 2 and y0 - 2 <= y < y1 + 2 for x, y in ink)):
        return None
    return bounds, part


def _slash(points, bounds):
    x0, y0, x1, y1 = bounds
    if not (3 <= x1 - x0 <= 12 and 9 <= y1 - y0 <= 28):
        return False
    rows = [sorted(x for x, y in points if y == row) for row in range(y0, y1)]
    if any(not row or len(row) > 3 or row[-1] - row[0] >= 3 for row in rows):
        return False
    centers = [sum(row) / len(row) for row in rows]
    # Quantization of a faint diagonal can move a row's center by a fraction of a pixel.
    return (3 <= centers[0] - centers[-1] <= 12
            and all(after - before <= .5 for before, after in zip(centers, centers[1:])))


def _mark(image, box, source_text):
    x0, y0, x1, y1 = box
    if x1 - x0 > 48 or y1 - y0 > 48 or any(char.isalnum() for char in source_text):
        return None
    component = _component(image, box)
    if component is None:
        return None
    bounds, points = component
    left, top, right, bottom = bounds
    if ((set(source_text) == {'_'} or source_text == '—')
            and 24 <= right - left <= 72 and bottom - top <= 3
            and x0 - left >= 6 and right - x1 >= 6
            and len({x for x, _ in points}) == right - left):
        return 'horizontal_rule', bounds, '_' if source_text == '—' else source_text
    if (x0 <= left and y0 <= top and right <= x1 and bottom <= y1
            and source_text.strip() == '/' and _slash(points, bounds)):
        return 'slash', bounds, '/'
    return None


def _peers(observation, observations):
    x0, y0, x1, y1 = observation['component_pixels']
    others, occupied = [], [y0]
    for peer in sorted(observations, key=lambda item: item['component_pixels'][1]):
        left, top, right, bottom = peer['component_pixels']
        if (peer['shape'] == observation['shape']
                and ('field_slash_order' in peer) == ('field_slash_order' in observation)
                and abs(left - x0) <= 2 and abs(right - x1) <= 2
                and abs((bottom - top) - (y1 - y0)) <= 1 and all(abs(top - y) >= 24 for y in occupied)):
            others.append(peer['order'])
            occupied.append(top)
    return others


def _read_raster(png, source_render_sha256):
    if (not isinstance(png, bytes) or not 0 < len(png) <= MAX_PNG_BYTES
            or not isinstance(source_render_sha256, str) or not re.fullmatch('[a-f0-9]{64}', source_render_sha256)
            or digest(png) != source_render_sha256):
        raise ValueError('Form-mark raster differs from the exact OCR checkpoint')
    with Image.open(io.BytesIO(png)) as source:
        if source.format != 'PNG' or source.width * source.height > MAX_PIXELS:
            raise ValueError('Unsupported form-mark raster')
        return source.convert('RGB')


def _observe_form_marks(image, words, *, limit=_MAX_WORDS, regions=None):
    if not isinstance(words, (tuple, list)) or len(words) > limit:
        raise ValueError('Form-mark source word count exceeds the review bound')
    observations, orders = [], set()
    for word in words:
        if not isinstance(word, dict) or not {'order', 'bbox', 'text'} <= word.keys():
            raise ValueError('Invalid form-mark source word')
        box = _geometry(word, image.size)
        if word['order'] in orders:
            raise ValueError('Repeated form-mark source order')
        orders.add(word['order'])
        result = _mark(image, box, word['text'])
        if result is not None:
            shape, component, separator = result
            if regions is not None and not _unshared(component, word['order'], regions):
                continue
            observations.append({'order': word['order'], 'source_pixels': box, 'source_glyph': word['text'],
                                 'shape': shape, 'component_pixels': component, 'proposed_separator': separator})
    observations = [proof for item in observations if (proof := _field_mark(image, item, observations, regions))]
    return [item | {'peer_orders': peers} for item in observations
            if len(peers := _peers(item, observations)) >= 2]


def _field_mark(image, item, observations, regions):
    if item['source_glyph'] != '—':
        return item
    _, top, right, end = item['component_pixels']
    nearby = []
    for other in observations:
        left, _, slash_right, bottom = other['component_pixels']
        if other['shape'] == 'slash' and -1 <= left - right <= 4 and 3 <= top - bottom <= 6:
            # Require another field rule on the same baseline across the slash.
            next_left = slash_right + 2
            if next_left + 16 <= image.width:
                for y in range(top, end):
                    baseline = next_left, y, next_left + 16, y + 1
                    if (image.crop(baseline).getextrema()[1] < _THRESHOLD
                            and (regions is None or _unshared(baseline, item['order'], regions))):
                        nearby.append((other['order'], baseline))
                        break
    if len(nearby) == 1:
        slash, rule = nearby[0]
        return item | {'field_slash_order': slash, 'field_rule_baseline_pixels': rule}
    return None


def observe_form_marks(png, source_render_sha256, words):
    """Return raster-bound form-mark candidates with independently located peer observations."""
    image = _read_raster(png, source_render_sha256)
    return {'source_render_sha256': source_render_sha256, 'dpi': DPI, 'threshold': _THRESHOLD,
            'candidates': _observe_form_marks(image.convert('L'), words)}


def _header_target(image, word):
    x0, y0, x1, y1 = _geometry(word, image.size)
    literal = unicodedata.normalize('NFC', word['text'])
    if not (8 <= x0 and 8 <= y0 < y1 <= image.height // 6 and x1 + 8 <= image.width
            and 32 <= x1 - x0 <= 520 and 12 <= y1 - y0 <= 160
            and len(literal) <= 80 and any(char.isalnum() for char in literal)
            and all(char.isprintable() and char != '\ufffd' and not char.isspace() for char in literal)):
        return None
    crop = x0 - 8, y0 - 8, x1 + 8, y1 + 8
    sample = image.crop(crop)
    ink = ImageChops.invert(sample).getbbox()
    # The graphic and all of its lettering must fit inside the observed OCR box.
    if ink is None or not (8 <= ink[0] < ink[2] <= sample.width - 8
                           and 8 <= ink[1] < ink[3] <= sample.height - 8):
        return None
    ink = tuple(edge + crop[index % 2] for index, edge in enumerate(ink))
    return {'word': word, 'literal': literal, 'crop': crop, 'ink': ink, 'sample': sample.tobytes()}


def _header_witness(image, target, words):
    crop, literal = target['crop'], target['literal']
    ink = target['ink']
    matching = []
    for word in words:
        left, top, right, bottom = _geometry(word, image.size)
        if left >= crop[2] or top >= crop[3] or right <= crop[0] or bottom <= crop[1]:
            continue
        if (unicodedata.normalize('NFC', word['text']) != literal
                or not crop[0] <= left <= ink[0] < ink[2] <= right <= crop[2]
                or not crop[1] <= top <= ink[1] < ink[3] <= bottom <= crop[3]):
            return None
        matching.append(word)
    return matching[0] if len(matching) == 1 else None


def _header_witnesses(document, page, image, targets, deadline):
    context = {'content_digest': document.document_sha256, 'page_count': document.page_count,
               'method_name': 'poppler-bbox-layout', 'method_version': document.version}
    peers = sorted(range(1, document.page_count + 1), key=lambda peer: abs(peer - page))
    orders = {target['word']['order'] for target in targets}
    for peer in peers[1:_MAX_HEADER_PEERS + 1]:
        if time.monotonic() >= deadline:
            break
        try:
            native = document.extract(peer, deadline=deadline)
            if decide(native, context, peer)['state'] != 'native_evidence':
                continue
            matches = [(target, _header_witness(image, target, native['words'])) for target in targets
                       if target['word']['order'] in orders]
            if any(word is not None for _, word in matches):
                png, _ = render_ocr_region(document, peer, None, deadline=deadline)
                witness_digest = digest(png)
                witness = _read_raster(png, witness_digest)
                if witness.size != image.size:
                    continue
                for target, word in matches:
                    if word is not None and witness.crop(target['crop']).tobytes() == target['sample']:
                        order = target['word']['order']
                        orders.remove(order)
                        yield order, {
                            'method': 'exact-repeated-header-literal', 'literal': target['literal'],
                            'crop_pixels': target['crop'], 'crop_rgb_sha256': digest(target['sample']),
                            'witness_page': peer, 'witness_render_sha256': witness_digest,
                            'witness_native_sha256': digest(canonical(native)), 'witness_word': word}
        except (OSError, ValueError):
            # A peer with invalid extraction or geometry cannot corroborate this mark.
            continue
        if not orders:
            break


def _unshared(bounds, order, regions):
    x0, y0, x1, y1 = (edge * _SCALE for edge in bounds)
    for word in regions['words']:
        if word['order'] == order:
            continue
        left, top, right, bottom = word['bbox']
        if left < x1 and right > x0 and top < y1 and bottom > y0:
            return False
    for word in regions['native']:
        left, top, right, bottom = word['bbox']
        if left < x1 and right > x0 and top < y1 and bottom > y0:
            return False
    return True


def certify_page_marks(document, page, regions, source_render_sha256, *, deadline=None):
    """Validate exact page marks without deleting lexical punctuation or graphic lettering."""
    deadline = min(time.monotonic() + 12, deadline) if deadline is not None else time.monotonic() + 12
    png, _ = render_ocr_region(document, page, None, deadline=deadline)
    image = _read_raster(png, source_render_sha256)
    unread = regions['unread']
    if len(unread) > _MAX_WORDS:
        raise ValueError('Form-mark source word count exceeds the review bound')
    unread_orders = {word['order'] for word in unread}
    # Legible page OCR slashes can corroborate a held mark in the same form column.
    witnesses = [word for word in regions['words']
                 if word['order'] not in unread_orders and word['text'].strip() == '/']
    selected = [*unread, *witnesses[:_MAX_WORDS]]
    observations = _observe_form_marks(image.convert('L'), selected, limit=2 * _MAX_WORDS, regions=regions)
    proofs = {item['order']: item | {'method': 'repeated-form-mark',
                                    'raster_threshold': _THRESHOLD,
                                    'literal': item['proposed_separator']} for item in observations
              if item['order'] in unread_orders}
    targets = [target for word in unread if word['order'] not in proofs
               if (target := _header_target(image, word)) is not None
               and _unshared(target['crop'], word['order'], regions)]
    if targets and document.page_count > 1:
        for order, proof in _header_witnesses(document, page, image, targets, deadline):
            proofs.setdefault(order, proof)
    return {order: proof | {'source_render_sha256': source_render_sha256,
                            'source_page': page, 'dpi': DPI} for order, proof in proofs.items()}
