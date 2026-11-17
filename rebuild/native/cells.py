"""Prove exact cell text and pair geometry from unchanged native word evidence."""
from collections import Counter, defaultdict
import hashlib
import itertools
import json
import math
import re


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _identity(native, layout):
    if not isinstance(native, dict) or not isinstance(layout, dict):
        raise ValueError('Native and layout JSON candidates required')
    checksum, page = native.get('document_sha256'), native.get('page')
    if (not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum)
            or type(page) is not int or not 1 <= page <= 2000 or layout.get('document_sha256') != checksum
            or type(layout.get('page')) is not int or layout['page'] != page
            or layout.get('page_map') != {'1': page} or type(layout['page_map']['1']) is not int or native.get('units') != 'pt'
            or not isinstance(native.get('method'), dict) or native['method'].get('name') != 'poppler-bbox-layout'):
        raise ValueError('Cell proof requires the same exact native/layout document and page')
    width, height = native.get('width'), native.get('height')
    if not all(_number(value) and value > 0 for value in (width, height)):
        raise ValueError('Finite native page dimensions required')
    structures = layout.get('structures')
    if not isinstance(structures, dict) or not isinstance(structures.get('page'), dict):
        raise ValueError('Structured layout page required')
    size = structures['page'].get('size')
    if (type(structures['page'].get('page_no')) is not int or structures['page']['page_no'] != page or not isinstance(size, dict)
            or size.get('width') != width or size.get('height') != height):
        raise ValueError('Native/layout page geometry differs')
    if len(_canonical(native)) > 8 * 1024 * 1024 or len(_canonical(layout)) > 16 * 1024 * 1024:
        raise ValueError('Cell proof input byte budget exceeded')
    return checksum, page, width, height


def _native_words(native, width, height):
    values, previous = native.get('words'), -1
    if not isinstance(values, list) or len(values) > 100000:
        raise ValueError('Bounded native words required')
    words = []
    for word in values:
        if (not isinstance(word, dict) or type(word.get('order')) is not int or not 0 <= word['order'] < 100000 or word['order'] <= previous
                or not isinstance(word.get('text'), str) or not word['text'] or len(word['text']) > 10000
                or not isinstance(word.get('bbox'), list) or len(word['bbox']) != 4
                or not all(_number(value) for value in word['bbox'])):
            raise ValueError('Invalid native word identity or geometry')
        box = [round(value, 6) for value in word['bbox']]
        if not 0 <= box[0] < box[2] <= width or not 0 <= box[1] < box[3] <= height:
            raise ValueError('Native word lies outside its original page')
        words.append((word['order'], word['text'], box))
        previous = word['order']
    return words


def _grid(cell):
    fields = ('start_row_offset_idx', 'end_row_offset_idx', 'start_col_offset_idx',
              'end_col_offset_idx', 'row_span', 'col_span')
    values = tuple(cell.get(key) for key in fields)
    if any(type(value) is not int or not 0 <= value <= 10000 for value in values):
        return None
    r0, r1, c0, c1, rows, columns = values
    return values if rows == r1 - r0 > 0 and columns == c1 - c0 > 0 else None


def _box(value, width, height):
    if not isinstance(value, dict) or not all(_number(value.get(key)) for key in ('l', 't', 'r', 'b')):
        return None
    left, top, right, bottom = [round(value[key], 6) for key in ('l', 't', 'r', 'b')]
    if value.get('coord_origin') == 'BOTTOMLEFT':
        top, bottom = round(height - top, 6), round(height - bottom, 6)
    elif value.get('coord_origin') != 'TOPLEFT':
        return None
    return [left, top, right, bottom] if 0 <= left < right <= width and 0 <= top < bottom <= height else None


def _cell(table, index, cell, words, dimensions, duplicate):
    grid = _grid(cell)
    box = _box(cell.get('bbox'), *dimensions)
    origin = cell.get('bbox', {}).get('coord_origin') if isinstance(cell.get('bbox'), dict) else None
    origin = origin if origin in ('TOPLEFT', 'BOTTOMLEFT') else None
    proof = {'table': table, 'cell': index, 'row': grid[0] if grid else None, 'column': grid[2] if grid else None,
             'state': 'pending', 'reason': None, 'native_word_orders': [], 'source_coord_origin': origin,
             'page_bbox': box, 'merged': bool(grid and (grid[4] > 1 or grid[5] > 1))}
    if grid is None or duplicate:
        proof['reason'] = 'cell_grid_ambiguous'
    elif box is None:
        proof['reason'] = 'cell_geometry_unresolved'
    elif not isinstance(cell.get('text'), str) or not cell['text'].strip():
        proof['reason'] = 'cell_text_empty'
    else:
        contained = [word for word in words if box[0] <= word[2][0] and box[1] <= word[2][1]
                     and word[2][2] <= box[2] and word[2][3] <= box[3]]
        if not contained:
            proof['reason'] = 'native_words_missing_in_cell'
        elif any('\ufffd' in word[1] or any(ord(char) < 32 for char in word[1]) for word in contained):
            proof['reason'] = 'native_word_unresolved'
        elif ' '.join(cell['text'].split()) != ' '.join(' '.join(word[1] for word in contained).split()):
            proof['reason'] = 'native_text_mismatch_in_cell'
        else:
            proof.update(state='native_supported', native_word_orders=[word[0] for word in contained])
    return proof


def _bands(orders, boxes):
    bands = []
    for top, bottom in sorted({(boxes[order][1], boxes[order][3]) for order in orders}):
        if bands and top <= bands[-1][1]:
            bands[-1][1] = max(bands[-1][1], bottom)
        else:
            bands.append([top, bottom])
    return bands


def _overlap(left, right):
    intersections, i, j = [], 0, 0
    while i < len(left) and j < len(right):
        top, bottom = max(left[i][0], right[j][0]), min(left[i][1], right[j][1])
        if top < bottom:
            intersections.append([top, bottom])
            if len(intersections) > 1:
                return None, 'physical_row_ambiguous'
        if left[i][1] <= right[j][1]:
            i += 1
        else:
            j += 1
    return (intersections[0], None) if intersections else (None, 'physical_row_mismatch')


def _associations(cells, words):
    groups, supported, pending = defaultdict(list), [], []
    boxes = {order: box for order, _, box in words}
    bands = {(cell['table'], cell['cell']): _bands(cell['native_word_orders'], boxes) for cell in cells if cell['state'] == 'native_supported'}
    for cell in cells:
        if cell['row'] is not None:
            groups[(cell['table'], cell['row'])].append(cell)
    budget = 20000
    for (table, row), entries in groups.items():
        for left, right in itertools.combinations(entries, 2):
            if budget == 0:
                pending.append({'table': table, 'row': row, 'cell_refs': [], 'reason': 'row_association_budget_exhausted'})
                return supported, pending
            budget -= 1
            pair = {'table': table, 'row': row, 'cell_refs': [left['cell'], right['cell']]}
            if left['state'] != 'native_supported' or right['state'] != 'native_supported':
                pair['reason'] = 'cell_pending'
            elif left['merged'] or right['merged']:
                pair['reason'] = 'merged_cell_association_unresolved'
            elif left['column'] == right['column'] or set(left['native_word_orders']) & set(right['native_word_orders']):
                pair['reason'] = 'cell_association_ambiguous'
            else:
                overlap, reason = _overlap(bands[(left['table'], left['cell'])], bands[(right['table'], right['cell'])])
                if overlap is not None:
                    supported.append({**pair, 'native_y_overlap': overlap})
                    continue
                pair['reason'] = reason
            pending.append(pair)
    return supported, pending


def prove_cells(native_candidate, layout_candidate):
    """Compare exact native text/geometry per cell and return references, never facts."""
    checksum, page, width, height = _identity(native_candidate, layout_candidate)
    words = _native_words(native_candidate, width, height)
    tables = layout_candidate['structures'].get('tables')
    if not isinstance(tables, list) or len(tables) > 1000:
        raise ValueError('Bounded layout tables required')
    cells, ranges, comparisons, references, source_cells = [], [], 0, 0, 0
    for table_index, table in enumerate(tables):
        if (not isinstance(table, dict) or not isinstance(table.get('prov'), list) or not table['prov']
                or any(not isinstance(prov, dict) or type(prov.get('page_no')) is not int or prov['page_no'] != page for prov in table['prov'])
                or not isinstance(table.get('data'), dict) or not isinstance(table['data'].get('table_cells'), list)):
            raise ValueError('Layout table provenance or cells unresolved')
        entries = table['data']['table_cells']
        source_cells += len(entries)
        if source_cells > 100000 or any(not isinstance(cell, dict) for cell in entries):
            raise ValueError('Cell proof source shape or size exceeded')
        grids = Counter(grid for cell in entries if (grid := _grid(cell)) is not None)
        for index, cell in enumerate(entries):
            if len(cells) >= 2048 or comparisons + len(words) > 2000000:
                ranges.append({'table': table_index, 'start_cell': index, 'end_cell_exclusive': len(entries), 'reason': 'cell_comparison_budget_exhausted'})
                break
            proof = _cell(table_index, index, cell, words, (width, height), grids[_grid(cell)] > 1)
            if references + len(proof['native_word_orders']) > 200000:
                ranges.append({'table': table_index, 'start_cell': index, 'end_cell_exclusive': len(entries), 'reason': 'cell_reference_budget_exhausted'})
                break
            cells.append(proof)
            comparisons += len(words)
            references += len(proof['native_word_orders'])
    associations, pending = _associations(cells, words)
    return {'format_version': 1, 'document_sha256': checksum, 'page': page,
            'native_candidate_sha256': hashlib.sha256(_canonical(native_candidate)).hexdigest(),
            'layout_candidate_sha256': hashlib.sha256(_canonical(layout_candidate)).hexdigest(),
            'scope': 'cell_text_and_pair_geometry_only', 'fact_approval': False, 'cells': cells,
            'associations': associations, 'pending_associations': pending,
            'pending_cell_refs': [{key: cell[key] for key in ('table', 'cell', 'reason')} for cell in cells if cell['state'] == 'pending'],
            'pending_cell_ranges': ranges}
