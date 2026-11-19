"""Rebuild contiguous OCR spans using the original table rules and cell ink."""
import io
from itertools import groupby

from rebuild.institutions.source import digest
from rebuild.listings.dossier_extraction_page import _overlap
from rebuild.listings.dossier_table_cells import (
    _MAX_RULE_WIDTH, _RULE_DARK, _closed_frame, _contains, _horizontal_crosses_rule,
    _interior, _numeric_tokens, _order_evidence, _outer_frame, _pixel_box, _ruled_cell, _word_ink,
)
from rebuild.listings.dossier_table_rows import _SCALE, _ink_bands
from rebuild.native.adapter import NativeExtractionError

_MAX_LAYOUT_WIDTH = 1440
_MAX_LAYOUT_HEIGHT = 720
_MAX_LAYOUT_WORDS = 160
_MAX_LAYOUT_CELLS = 6
_MAX_LAYOUT_EXPANSIONS = 3
_MAX_OCR_OVERHANG = 4
_INK_THRESHOLD = 220


def _covering_frame(gray, bbox):
    frame = _ruled_cell(gray, bbox, max_width=_MAX_LAYOUT_WIDTH, max_height=_MAX_LAYOUT_HEIGHT)
    if frame is not None:
        return frame
    x0, y0, x1, y1 = _pixel_box(bbox)
    pad = _MAX_OCR_OVERHANG
    inset = (x0 + pad, y0 + pad, x1 - pad, y1 - pad)
    if inset[0] < inset[2] and inset[1] < inset[3]:
        return _ruled_cell(gray, tuple(edge * _SCALE for edge in inset),
                           max_width=_MAX_LAYOUT_WIDTH, max_height=_MAX_LAYOUT_HEIGHT)
    return None


def _source_span(regions, gray, frame, target):
    inner, outer = _interior(frame), _outer_frame(frame)
    words = regions['words']
    indices = [i for i, word in enumerate(words) if _overlap(inner, _pixel_box(word['bbox']))]
    if (not indices or indices[-1] - indices[0] + 1 != len(indices) or len(indices) > _MAX_LAYOUT_WORDS
            or any(_overlap(outer, _pixel_box(word['bbox'])) for word in regions['native'])):
        return None
    affected = words[indices[0]:indices[-1] + 1]
    if target['order'] not in {word['order'] for word in affected}:
        return None
    pixels = gray.load()
    left, top, right, bottom = outer
    padded = (max(0, left - _MAX_OCR_OVERHANG), max(0, top - _MAX_OCR_OVERHANG),
              min(gray.width, right + _MAX_OCR_OVERHANG), min(gray.height, bottom + _MAX_OCR_OVERHANG))
    for word in affected:
        box = _pixel_box(word['bbox'])
        if not _contains(padded, box):
            return None
        if not _contains(outer, box):
            x0, y0, x1, y1 = box
            # A loose OCR rectangle can cross a rule. Its exterior must account
            # for neither a neighboring glyph nor any visible clipped fragment.
            if any(pixels[x, y] != 255 for y in range(y0, y1) for x in range(x0, x1)
                   if not (left <= x < right and top <= y < bottom)):
                return None
    return affected


def _split_columns(gray, frame):
    west, north, east, south = frame
    x0, y0, x1, y1 = _interior(frame)
    pixels = gray.load()
    def uninterrupted(x):
        return all(pixels[x, y] < _RULE_DARK for y in range(y0, y1))

    rules = [west]
    for dark, group in groupby(range(x0, x1), key=uninterrupted):
        if not dark:
            continue
        run = list(group)
        if len(run) > _MAX_RULE_WIDTH:
            return None
        rules.append((run[0], run[-1] + 1))
    rules.append(east)
    if len(rules) - 1 > _MAX_LAYOUT_CELLS:
        return None
    pairs = list(zip(rules, rules[1:]))
    cells = [(left, north, right, south) for left, right in pairs]
    if any(right[0] - left[1] < 12 for left, right in pairs) or any(
            not _closed_frame(pixels, cell) for cell in cells):
        return None
    return cells


def _row_cells(gray, frame, *, local=True):
    west, north, east, south = frame
    left, top, right, bottom = _interior(frame)
    pixels = gray.load()
    # A recovered span can cover adjacent rows when OCR detects a word
    # across the shared rule. Split only on a full observed separator.
    rules = [north]
    for dark, group in groupby(range(top, bottom), key=lambda y: all(
            pixels[x, y] < _RULE_DARK for x in range(left, right))):
        if dark:
            run = list(group)
            if len(run) > _MAX_RULE_WIDTH or len(rules) >= _MAX_LAYOUT_CELLS:
                return None
            rules.append((run[0], run[-1] + 1))
    rules.append(south)
    cells = []
    for above, below in zip(rules, rules[1:]):
        row = _split_columns(gray, (west, above, east, below))
        if not row or below[0] - above[1] < 12:
            return None
        if local and len(row) > 1:
            refined = [_row_cells(gray, cell, local=False) for cell in row]
            if any(part is None for part in refined):
                return None
            row = sorted((cell for part in refined for cell in part), key=lambda cell: (cell[1][0], cell[0][0]))
        if len(cells) + len(row) > _MAX_LAYOUT_CELLS:
            return None
        cells.extend(row)
    return cells


def _layout_cells(gray, frame):
    rows = _row_cells(gray, frame)
    if rows and (len(rows) == 1 or any(cell[1] != frame[1] for cell in rows)):
        return rows
    # A separator ending at a merged cell is not a whole-table row rule.
    # Split the verified columns first so each can have its own row spans.
    columns = rows if rows is not None else _split_columns(gray, frame)
    if not columns or len(columns) == 1:
        return None
    cells = []
    for column in columns:
        subcells = _row_cells(gray, column)
        if subcells is None or len(cells) + len(subcells) > _MAX_LAYOUT_CELLS:
            return None
        cells.extend(subcells)
    return sorted(cells, key=lambda cell: (cell[1][0], cell[0][0]))


def _horizontal_rule_shoulders(gray, inner):
    left, top, right, bottom = inner
    if right - left < 32:
        return ()
    pixels = gray.load()
    shoulders = []
    for y, rule_y, next_y in ((top, top - 1, top + 1), (bottom - 1, bottom, bottom - 2)):
        shade = pixels[left + 1, y]
        # The rule's antialiasing has one constant shade along its middle.
        # Adjacent vertical rules can darken only its two junction pixels.
        if (_RULE_DARK <= shade < 255
                and all(pixels[x, y] == shade for x in range(left + 1, right - 1))
                and all(shade - 24 <= pixels[x, y] <= shade for x in (left, right - 1))
                and all(pixels[x, rule_y] < _RULE_DARK and pixels[x, next_y] >= 220
                        for x in range(left, right))):
            shoulders.append((y, shade))
    return tuple(shoulders)


def _vertical_rule_shoulders(gray, inner):
    left, top, right, bottom = inner
    if bottom - top < 12:
        return ()
    pixels = gray.load()
    shoulders = []
    for x, rule, neighbor in ((left, left - 1, left + 1), (right - 1, right, right - 2)):
        shade = pixels[x, top]
        # A blended rule occupies a whole uniform track. Require a dark
        # supporting rule and a brighter track toward the cell's text.
        if (_RULE_DARK <= shade < 255 and all(
                pixels[x, y] == shade and pixels[rule, y] < _RULE_DARK
                and pixels[neighbor, y] > shade for y in range(top, bottom))):
            shoulders.append((x, shade))
    return tuple(shoulders)


def _recognize_cell(raster, frame, affected):
    physical = inner = _interior(frame)
    shoulders = _horizontal_rule_shoulders(raster.gray, physical)
    if shoulders:
        x0, y0, x1, y1 = physical
        ruled_rows = {row for row, _ in shoulders}
        inner = x0, y0 + (y0 in ruled_rows), x1, y1 - (y1 - 1 in ruled_rows)
    vertical = _vertical_rule_shoulders(raster.gray, inner)
    if vertical:
        x0, y0, x1, y1 = inner
        ruled_columns = {column for column, _ in vertical}
        inner = x0 + (x0 in ruled_columns), y0, x1 - (x1 - 1 in ruled_columns), y1
    rgb = raster.image.crop(inner)
    with io.BytesIO() as output:
        rgb.save(output, format='PNG')
        receipt = {'rules_pixels': frame, 'interior_pixels': inner, 'render_sha256': digest(output.getvalue())}
    if shoulders:
        receipt |= {'physical_interior_pixels': physical, 'horizontal_rule_shoulders': shoulders}
    if vertical:
        receipt |= {'physical_interior_pixels': physical, 'vertical_rule_shoulders': vertical}
    gray = rgb.convert('L')
    if all(low == 255 for low, _ in rgb.getextrema()):
        return receipt | {'blank': True}, set()
    result = _ink_bands(gray, min_bands=1, max_bands=12, ink_threshold=_INK_THRESHOLD,
                        detached_marks=True, min_gap=1)
    if result is None:
        return receipt | {'issue': 'layout_cell_lines_not_separated'}, set()
    rows, bands, separators = result
    if (rows[0] or rows[-1] or any(0 in row or rgb.width - 1 in row for row in rows)
            or any(kind != 'whitespace' for _, _, kind in separators)
            or _horizontal_crosses_rule(raster.image, frame, rows)):
        return receipt | {'issue': 'layout_cell_ink_touches_rule'}, set()
    covered = {word['order'] for word in affected if _word_ink(rows, inner[:2], [word])}
    try:
        receipt |= raster._recognize(rgb, rows, bands, inner)
    except (NativeExtractionError, OSError) as error:
        return receipt | {'issue': 'layout_cell_ocr_unavailable', 'detail': str(error)[:240]}, covered
    if len(receipt['lines']) != len(bands) or any('literal' not in line for line in receipt['lines']):
        return receipt | {'issue': 'layout_cell_literal_unresolved'}, covered
    return receipt | {'literal': '\n'.join(line['literal'] for line in receipt['lines'])}, covered


def _neighbor_frame(raster, frame, affected, conflicts):
    inner = _interior(frame)
    boxes = [inner, *(_pixel_box(word['bbox']) for word in affected + conflicts)]
    bounds = (min(box[0] for box in boxes), min(box[1] for box in boxes),
              max(box[2] for box in boxes), max(box[3] for box in boxes))
    expanded = _covering_frame(raster.gray, tuple(edge * _SCALE for edge in bounds))
    if expanded and expanded != frame and _contains(_outer_frame(expanded), _outer_frame(frame)):
        return expanded
    return None


def _layout_frame(raster, bbox, target):
    frame = _covering_frame(raster.gray, bbox)
    if frame is None:
        return None, None, 'layout_enclosing_table_rules_unresolved'
    words = raster.regions['words']
    for expansion in range(_MAX_LAYOUT_EXPANSIONS + 1):
        affected = _source_span(raster.regions, raster.gray, frame, target)
        conflicts = _order_evidence(words, affected, frame)['conflicts'] if affected else []
        if affected and not conflicts:
            return frame, affected, None
        issue = 'layout_external_order_unresolved' if conflicts else 'layout_source_span_unresolved'
        if affected is None:
            inner = _interior(frame)
            indices = [i for i, word in enumerate(words) if _overlap(inner, _pixel_box(word['bbox']))]
            affected = words[indices[0]:indices[-1] + 1] if indices else []
        # Expanding is legal only into a larger closed frame. The next
        # iteration verifies every intervening OCR word against that frame.
        if expansion == _MAX_LAYOUT_EXPANSIONS or not 0 < len(affected) <= _MAX_LAYOUT_WORDS:
            break
        expanded = _neighbor_frame(raster, frame, affected, conflicts)
        if expanded is None:
            break
        frame = expanded
    return frame, affected, issue


def _line_replacement(gray, whole, target):
    if whole.get('issue') != 'layout_cell_literal_unresolved' or len(whole['cells']) != 1:
        return whole
    cell = whole['cells'][0]
    target_box = _pixel_box(target['bbox'])
    for line in cell['lines']:
        if 'literal' not in line or not _contains(line['source_band_pixels'], target_box):
            continue
        bounds = line['source_band_pixels']
        selected = []
        for word in whole['source_words']:
            box = _pixel_box(word['bbox'])
            if _contains(bounds, box) and gray.crop(box).getextrema()[0] < _INK_THRESHOLD:
                selected.append(word)
            elif box[3] > bounds[1] and box[1] < bounds[3]:
                return whole
        if not selected:
            return whole
        first, last = selected[0]['order'], selected[-1]['order']
        # The ruled cell already establishes external order. Keep each other
        # line on its original side of the replaced segment inside the cell.
        for word in whole['source_words']:
            if word['order'] < first and _pixel_box(word['bbox'])[3] > bounds[1]:
                return whole
            if word['order'] > last and _pixel_box(word['bbox'])[1] < bounds[3]:
                return whole
        if (len(selected) != sum(first <= word['order'] <= last for word in whole['source_words'])
                or _numeric_tokens(word['text'] for word in selected) != _numeric_tokens(line['literal'].split())):
            return whole
        return {'source_render_sha256': whole['source_render_sha256'], 'rules_pixels': whole['rules_pixels'],
                'source_words': selected, 'method': 'bounded-table-cell-line', 'literal': line['literal'],
                'source_band_pixels': bounds, 'cell_observation': whole}
    return whole


def _embedded_number_replacement(raster, whole, target):
    if (raster.raw_number_source is None or whole.get('issue') != 'layout_cell_literal_unresolved'
            or len(whole['cells']) != 1 or whole['source_words'] != [target]):
        return whole
    cell = whole['cells'][0]
    if len(cell['lines']) != 1 or cell['lines'][0]['issue'] != 'cell_line_lacks_independent_coverage':
        return whole
    from rebuild.listings.dossier_embedded_number import certify_embedded_number

    try:
        proof = certify_embedded_number(*raster.raw_number_source, raster.ocr, target,
                                        cell.get('physical_interior_pixels', cell['interior_pixels']), cell['rules_pixels'])
    except (NativeExtractionError, OSError, ValueError) as error:
        return whole | {'embedded_number_issue': str(error)[:240]}
    if proof is None:
        return whole
    return {'source_render_sha256': whole['source_render_sha256'], 'rules_pixels': whole['rules_pixels'],
            'source_words': [target], 'method': 'bounded-table-embedded-number', 'literal': proof['literal'],
            'cell_observation': whole, 'embedded_number': proof}


def certify_layout(raster, target):
    """Return the source-bound replacement for a row span or the reason it remains held."""
    frame, affected, issue = _layout_frame(raster, target['bbox'], target)
    receipt = {'source_render_sha256': raster.render_sha256, 'rules_pixels': frame}
    if issue:
        return receipt | {'issue': issue}
    cells = _layout_cells(raster.gray, frame)
    if cells is None:
        return receipt | {'issue': 'layout_column_rules_unresolved'}
    if frame not in raster.layouts:
        if len(raster.layouts) >= _MAX_LAYOUT_CELLS:
            return receipt | {'issue': 'layout_candidate_budget_reached'}
        raster.layouts[frame] = _recognize_layout(raster, cells, affected, receipt)
    reading = _line_replacement(raster.gray, raster.layouts[frame], target)
    return _embedded_number_replacement(raster, reading, target)


def _recognize_layout(raster, cells, affected, receipt):
    receipt |= {'source_words': affected, 'cells': [], 'reading_order': 'row-major-cells',
                'ink_threshold': _INK_THRESHOLD,
                'method': 'bounded-table-layout'}
    covered = set()
    for cell in cells:
        members = _cell_members(raster.gray, cell, affected)
        reading, orders = _recognize_cell(raster, cell, members)
        reading['source_word_orders'] = [word['order'] for word in members]
        receipt['cells'].append(reading)
        covered.update(orders)
        if 'issue' in reading:
            receipt['issue'] = reading['issue']
            return receipt
    if covered != {word['order'] for word in affected}:
        receipt['issue'] = 'layout_source_word_has_no_ink'
        return receipt
    literal = '\n'.join(cell['literal'] for cell in receipt['cells'] if 'literal' in cell)
    if _numeric_tokens(word['text'] for word in affected) != _numeric_tokens(literal.split()):
        receipt['issue'] = 'layout_numeric_tokens_changed'
    else:
        receipt['literal'] = literal
    return receipt


def _cell_members(gray, cell, words):
    left, top, right, bottom = _interior(cell)
    members = []
    for word in words:
        x0, y0, x1, y1 = _pixel_box(word['bbox'])
        box = max(left, x0), max(top, y0), min(right, x1), min(bottom, y1)
        if box[0] < box[2] and box[1] < box[3] and gray.crop(box).getextrema()[0] < _INK_THRESHOLD:
            members.append(word)
    return members
