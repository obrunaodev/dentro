"""Extract cited immediate-vacancy counts from supported continued tables."""
import hashlib
import html
import math
import re

from collectors.banks import normalized
from .ingestion_role_tables import _docling_grid, _pipe_cells
from .ingestion_table_continuation import _physical_continuation


def continued_immediate_vacancies(previous, page):
    """Return a count only for an unambiguous complete physical vacancy table."""
    for value in (previous, page):
        if (not isinstance(value, dict) or type(value.get('page')) is not int
                or not isinstance(value.get('text'), str) or len(value['text']) > 200000
                or value.get('validation', {}).get('accepted') is not True):
            raise ValueError('Vacancy allocation requires accepted bounded pages')
    if previous['page'] + 1 != page['page'] or not _physical_continuation(page, previous):
        return None
    header = _grouped_header(previous, page)
    if header is None:
        return None
    grid, first, total, locator = header
    text_rows = _text_rows(page)
    if text_rows is None or len(text_rows) != len(grid):
        return None
    counts = _counts(grid, first, total, page['text'], text_rows)
    if counts is None:
        return None
    return {'total': sum(row['count'] for row in counts), 'rows': counts,
            'header': {'page': previous['page'], 'table_index': len(previous['layout']['tables']) - 1,
                       'text_sha256': hashlib.sha256(previous['text'].encode()).hexdigest()},
            'table': {'page': page['page'], 'table_index': 0, 'table_ref': locator['table_ref'],
                      'text_sha256': hashlib.sha256(page['text'].encode()).hexdigest(),
                      'first_count_column': first, 'total_column': total}}


def _grouped_header(previous, page):
    parent = previous['layout']['tables'][-1].get('data', {})
    if not isinstance(parent, dict):
        return None
    cells = parent.get('table_cells')
    if (parent.get('num_rows') != 1 or not isinstance(cells, list) or len(cells) > 32
            or any(not isinstance(cell, dict) or not isinstance(cell.get('text'), str) for cell in cells)):
        return None
    width = parent.get('num_cols')
    if type(width) is not int or not 2 <= width <= 32 or len(cells) != width:
        return None
    if any(cell.get('start_row_offset_idx') != 0 or cell.get('end_row_offset_idx') != 1
           or cell.get('start_col_offset_idx') != index or cell.get('end_col_offset_idx') != index + 1
           for index, cell in enumerate(cells)):
        return None
    headers = [cell for cell in cells if isinstance(cell, dict) and cell.get('column_header') is True]
    if not any(re.fullmatch(r'cargos?\s*/\s*especialidades?', normalized(cell['text']).strip()) for cell in headers):
        return None
    immediate = [cell for cell in headers if normalized(cell.get('text', '')).strip() == 'vagas imediatas']
    if len(immediate) != 1 or len(headers) < 3:
        return None
    centers = [_center(cell) for cell in headers]
    if any(center is None for center in centers) or centers != sorted(centers) or len(set(centers)) != len(centers):
        return None
    position = headers.index(immediate[0])
    if position == 0 or position == len(headers) - 1:
        return None
    if not re.search(r'\blimite de aprovados\b', normalized(headers[position + 1]['text'])):
        return None
    try:
        grid, locator = _docling_grid(page['layout']['tables'][0], 0, page['page'])
    except ValueError:
        return None
    if locator['invalid_rows'] or len(grid) > 129:
        return None
    leaves = grid[0]
    totals = [index for index, cell in enumerate(leaves) if cell is not None
              and cell['column_header'] and normalized(cell['text']).strip() == 'total']
    if len(totals) != 2 or totals[0] < 2 or totals[1] - totals[0] < 2:
        return None
    width = totals[1] - totals[0]
    first = totals[0] - width + 1
    if first < 1 or totals[1] != len(leaves) - 1:
        return None
    left = [_leaf_label(cell) for cell in leaves[first:totals[0] + 1]]
    right = [_leaf_label(cell) for cell in leaves[totals[0] + 1:totals[1] + 1]]
    if None in left or left != right or len(set(left)) != len(left):
        return None
    # Distinct grouped totals are usable only when the total's physical position
    # falls between the neighbouring parent-label centres.
    raw = page['layout']['tables'][0]['data']['table_cells']
    leaf = [cell for cell in raw if cell.get('start_row_offset_idx') == 0
            and cell.get('start_col_offset_idx') == totals[0]]
    center = _center(leaf[0]) if len(leaf) == 1 else None
    if center is None or not (centers[position - 1] + centers[position]) / 2 < center < (centers[position] + centers[position + 1]) / 2:
        return None
    return grid, first, totals[0], locator


def _center(cell):
    box = cell.get('bbox')
    if not isinstance(box, dict) or box.get('coord_origin') != 'TOPLEFT':
        return None
    left, right = box.get('l'), box.get('r')
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in (left, right)) or left >= right:
        return None
    return (left + right) / 2


def _leaf_label(cell):
    if cell is None or not cell['column_header'] or cell['end_column'] != cell['column'] + 1:
        return None
    value = normalized(cell['text']).strip()
    return value if re.fullmatch(r'[a-z0-9 ]{1,40}', value) else None


def _text_rows(page):
    # The next numbered section proves that this physical table ended on the page.
    # A page ending in a table or a mere legend can continue on the next page.
    lines = page['text'].splitlines()
    first = next((index for index, line in enumerate(lines) if line.lstrip().startswith('|')), None)
    if first is None or first + 1 >= len(lines):
        return None
    separator = _pipe_cells(lines[first + 1])
    if separator is None or not all(re.fullmatch(r':?-{3,}:?', value.strip()) for value in separator):
        return None
    rows = [_pipe_cells(lines[first])]
    index = first + 2
    while index < len(lines) and lines[index].lstrip().startswith('|'):
        rows.append(_pipe_cells(lines[index]))
        index += 1
    tail = '\n'.join(lines[index:])
    ending = re.search(r'(?m)^\s*#{1,6}\s+\d+(?:\.\d+)*\s+\S', tail)
    if ending is None or re.search(r'(?m)^\s*\|', tail[:ending.start()]):
        return None
    if re.search(r'\b(?:continua|continuacao|prossegue)\b', normalized(tail[:ending.start()])):
        return None
    return rows


def _counts(grid, first, total, text, text_rows):
    zero_mark = re.search(r'(?im)^\s*\*\s*nao ha provimento de vagas imediatas\b', normalized(text)) is not None
    result = []
    for index, row in enumerate(grid[1:], 1):
        if row[0] is None or not row[0]['text'].strip() or len(row[0]['text']) > 500:
            return None
        cells = row[first:total + 1]
        if any(cell is None or cell['row'] != index or cell['end_row'] != index + 1
               or cell['end_column'] != cell['column'] + 1 or cell['column_header'] for cell in cells):
            return None
        numbers = [_number(cell['text'], zero_mark) for cell in cells]
        if any(value is None for value in numbers) or sum(numbers[:-1]) != numbers[-1]:
            return None
        if len(text_rows[index]) != len(row):
            return None
        displayed = [_number(html.unescape(value), zero_mark) for value in text_rows[index][first:total + 1]]
        if displayed != numbers or ' '.join(normalized(html.unescape(text_rows[index][0])).split()) != ' '.join(normalized(row[0]['text']).split()):
            return None
        result.append({'row': index, 'count': numbers[-1], 'role': row[0]['text'],
                       'cell': {'row': index, 'column': total}})
    return result or None


def _number(text, zero_mark):
    value = text.strip()
    if value == '*' and zero_mark:
        return 0
    match = re.fullmatch(r'(\d{1,6})(?:\s*\|)?', value)
    return int(match.group(1)) if match else None
