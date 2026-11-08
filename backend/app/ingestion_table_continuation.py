"""Interpret explicitly continued vacancy tables within one caller-qualified owned document."""
import hashlib
import re

from collectors.banks import normalized
from .ingestion_role_tables import _docling_grid, _header_columns, _vacancy_rows


def continuation_rows(page, previous):
    """Return rows only when adjacent physical tables explicitly continue a vacancy section."""
    if not isinstance(page, dict) or not isinstance(previous, (dict, type(None))):
        raise ValueError('Invalid continued table pages')
    if previous is None:
        return []
    for value in (page, previous):
        if (type(value.get('page')) is not int or not isinstance(value.get('text'), str)
                or len(value['text']) > 200000 or value.get('validation', {}).get('accepted') is not True):
            raise ValueError('Continued tables require accepted bounded physical pages')
    if previous['page'] + 1 != page['page']:
        return []
    marker = re.match(r'^\s*(?:quadro de (?:cargos(?: e vagas)?|vagas)|cargos e vagas)\s*[-–—:(]*\s*continua(?:cao|c[aã]o)?\b', normalized(page['text']))
    if marker is None and not _physical_continuation(page, previous):
        return []
    if re.search(r'\b(?:conteudo programatico|programa de provas|bibliografia|novo edital)\b', normalized(page['text'][:1000])):
        return []
    if re.search(r'\b(?:conteudo programatico|programa de provas|bibliografia)\b', normalized(previous['text'])):
        return []
    if not isinstance(previous.get('layout'), dict) or not isinstance(page.get('layout'), dict):
        return []
    prior = previous['layout'].get('tables', [])
    current = page['layout'].get('tables', [])
    if not isinstance(prior, list) or not isinstance(current, list) or not prior or not current or len(prior) > 64 or len(current) > 64:
        return []
    try:
        headers, header_locator = _docling_grid(prior[-1], len(prior) - 1, previous['page'])
        data, locator = _docling_grid(current[0], 0, page['page'])
    except ValueError:
        return []
    return _continued_rows(page, previous, headers, header_locator, data, locator)


def _continued_rows(page, previous, grid, header_locator, data, locator):
    if len(grid[0]) != len(data[0]) or header_locator['invalid_rows'] or any(
            cell is not None and cell['column_header'] for row in data for cell in row):
        return []
    count = 1
    while count < len(grid) and all(cell is None or cell['column_header'] for cell in grid[count]):
        count += 1
    if count > 8 or count == len(grid):
        return []
    columns = _header_columns(grid[:count])
    if len(columns['title']) != 1 or not columns['vacancies']:
        return []
    # The preceding section must itself be a positively recognized vacancy table.
    # Matching column widths alone would also accept a syllabus or requirements table.
    if not _vacancy_rows(grid, header_locator, previous['text'], 0, []):
        return []
    header_text = '\n'.join(' | '.join(cell['text'] if cell else '' for cell in row) for row in grid[:count])
    rows = _vacancy_rows([*grid[:count], *data], locator, header_text + '\n' + page['text'], 0, [])
    for row in rows:
        row['locator']['row_index'] -= count
        row['passage'] = ' | '.join(cell['text'] if cell is not None else '' for cell in data[row['locator']['row_index']])
        row['locator']['header_rows'] = []
        row['locator']['continued_header'] = {**header_locator, 'page': previous['page'], 'header_rows': list(range(count))}
        row['header_evidence'] = {'page': previous['page'], 'passage': header_text,
            'text_sha256': hashlib.sha256(previous['text'].encode()).hexdigest(),
            'table_locator': row['locator']['continued_header']}
    return rows


def _physical_continuation(page, previous):
    # Identical column counts alone are insufficient: require a table cut across
    # adjacent page edges, aligned horizontal extents and no intervening heading.
    import math
    boxes = []
    for value, last in ((previous, True), (page, False)):
        layout = value.get('layout')
        if not isinstance(layout, dict) or not isinstance(layout.get('tables'), list) or not layout['tables']:
            return False
        size = layout.get('page', {}).get('size', {})
        width, height = size.get('width'), size.get('height')
        if any(type(number) not in (int, float) or not math.isfinite(number) or number <= 0 for number in (width, height)):
            return False
        table = layout['tables'][-1 if last else 0]
        proof = table.get('prov')
        if not isinstance(proof, list) or len(proof) != 1 or proof[0].get('page_no') != value['page']:
            return False
        box = proof[0].get('bbox', {})
        if box.get('coord_origin') != 'BOTTOMLEFT' or any(type(box.get(key)) not in (int, float)
                or not math.isfinite(box[key]) for key in ('l','r','t','b')):
            return False
        if not (0 <= box['l'] < box['r'] <= width and 0 <= box['b'] < box['t'] <= height):
            return False
        edge_gap = box['b'] if last else height - box['t']
        if edge_gap > height * .1:
            return False
        if not last:
            for block in layout.get('blocks', []):
                if block.get('label') in ('page_header', 'page_footer'):
                    continue
                if any(item.get('page_no') == value['page'] and item.get('bbox', {}).get('b', -1) >= box['t']
                       for item in block.get('prov', [])):
                    return False
        boxes.append((box, width))
    return all(abs(boxes[0][0][key] - boxes[1][0][key]) <= min(boxes[0][1], boxes[1][1]) * .01
               for key in ('l', 'r'))
