"""Derive a narrow same-page workplace hypothesis from four qualified cells."""
import unicodedata

from rebuild.native.cells import _bands, _grid, _native_words


CELL_ROLES = ('title_header', 'workplace_header', 'title', 'workplace')
TITLE_HEADERS = frozenset({'emprego público', 'cargo'})
WORKPLACE_HEADER = 'local da vaga'
RULE_VERSION = 1


def _label(text):
    return unicodedata.normalize('NFC', ' '.join(text.split())).casefold()


def validate_locators(locators):
    """Require four distinct original cell references in a single bounded table."""
    if type(locators) is not dict or set(locators) != set(CELL_ROLES):
        raise ValueError('Four exact allocation cell locators are required')
    references = []
    for role in CELL_ROLES:
        ref = locators[role]
        if (type(ref) is not dict or set(ref) != {'table', 'cell'}
                or type(ref['table']) is not int or not 0 <= ref['table'] < 1000
                or type(ref['cell']) is not int or not 0 <= ref['cell'] < 100000):
            raise ValueError('Each allocation locator must contain only bounded table and cell indices')
        references.append((ref['table'], ref['cell']))
    if len(set(references)) != 4 or len({table for table, _ in references}) != 1:
        raise ValueError('Allocation cells must be distinct and share one original table')


def _interval(left, right):
    low, high = max(left[0], right[0]), min(left[1], right[1])
    return [low, high] if low < high else None


def _cell(proof, words, boxes):
    if proof is None or proof['state'] != 'native_supported' or proof['merged']:
        raise ValueError('Allocation requires four individually supported, unmerged cells')
    orders = proof['native_word_orders']
    bands = _bands(orders, boxes)
    text = ' '.join(' '.join(words[order] for order in orders).split())
    if len(bands) != 1 or not 1 <= len(orders) <= 64 or not 0 < len(text.encode()) <= 512:
        raise ValueError('Allocation requires bounded literal text on one physical band per cell')
    x_band = [min(boxes[order][0] for order in orders), max(boxes[order][2] for order in orders)]
    return {**{key: proof[key] for key in ('table', 'cell', 'row', 'column', 'page_bbox', 'native_word_orders')},
            'text': text, 'x_band': x_band, 'y_band': bands[0]}


def _rows(layout, selected, associations):
    title_header, workplace_header, title, workplace = (selected[key] for key in CELL_ROLES)
    if _label(title_header['text']) not in TITLE_HEADERS or _label(workplace_header['text']) != WORKPLACE_HEADER:
        raise ValueError('Allocation requires a named role-title header and the Local da Vaga header')
    overlap = _interval(title['y_band'], workplace['y_band'])
    pair = {'table': title['table'], 'row': title['row'], 'cell_refs': sorted((title['cell'], workplace['cell'])),
            'native_y_overlap': overlap}
    if title['row'] != workplace['row'] or not overlap or pair not in associations:
        raise ValueError('Title and workplace lack the same qualified physical body row')
    header_band = _interval(title_header['y_band'], workplace_header['y_band'])
    if (title_header['row'] != workplace_header['row'] or not header_band or title_header['row'] >= title['row']
            or max(title_header['y_band'][1], workplace_header['y_band'][1]) >= min(title['y_band'][0], workplace['y_band'][0])
            or title['column'] == workplace['column'] or _interval(title['x_band'], workplace['x_band'])
            or _interval(title_header['x_band'], workplace_header['x_band'])):
        raise ValueError('Allocation headers must share one preceding physical row and separate columns')
    for header, cell in ((title_header, title), (workplace_header, workplace)):
        if header['column'] != cell['column'] or not _interval(header['x_band'], cell['x_band']):
            raise ValueError('Allocation value does not align with its named column')
    entries = layout['structures']['tables'][title['table']]['data']['table_cells']
    _check_boundary(entries, selected, title_header['row'], title['row'], {title['column'], workplace['column']})
    return pair


def _check_boundary(entries, selected, header_row, value_row, columns):
    for index, entry in enumerate(entries):
        grid = _grid(entry)
        if grid is None:
            raise ValueError('Allocation table contains unresolved cell spans')
        row, end, left, right, _, _ = grid
        if any(cell['cell'] != index and row <= cell['row'] < end and left <= cell['column'] < right
               for cell in selected.values()):
            raise ValueError('Another layout cell overlaps a selected allocation cell')
        if not header_row < row < value_row:
            continue
        occupied = {column for column in columns if left <= column < right}
        text = _label(entry.get('text', '')) if isinstance(entry.get('text'), str) else ''
        # Repeated section headers can have no column_header flag in the retained layout.
        if occupied and (occupied == columns or entry.get('column_header') is True
                         or text in TITLE_HEADERS or text == WORKPLACE_HEADER):
            raise ValueError('An intervening header or merged band breaks the named column binding')


def _select_cells(native, layout, proof, locators):
    """Project literal material from a recomputed current native/layout cell proof."""
    validate_locators(locators)
    native_words = _native_words(native, native['width'], native['height'])
    words = {order: text for order, text, _ in native_words}
    boxes = {order: box for order, _, box in native_words}
    by_ref = {(item['table'], item['cell']): item for item in proof['cells']}
    selected = {role: _cell(by_ref.get((ref['table'], ref['cell'])), words, boxes)
                for role, ref in locators.items()}
    orders = [order for cell in selected.values() for order in cell['native_word_orders']]
    if len(orders) != len(set(orders)):
        raise ValueError('Allocation cell references share physical native words')
    pair = _rows(layout, selected, proof['associations'])
    return {'cells': selected, 'same_row': pair, 'title': selected['title']['text'],
            'workplace': selected['workplace']['text'], 'fact_approval': False}
