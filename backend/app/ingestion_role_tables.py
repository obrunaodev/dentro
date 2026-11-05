"""Read vacancy rows without treating a requirement column or neighbouring row as a job."""
import re

from collectors.banks import normalized

HEADERS = {
    'title': r'(?:cargo|cargos|emprego(?: publico)?|denominacao (?:do cargo|do emprego)|cargo\s*/\s*(?:area|especialidade))',
    'specialty': r'(?:especialidade|area(?: de (?:atuacao|especialidade))?)',
    'vacancies': r'(?:vagas?(?: (?:ofertadas|imediatas|totais|ac|pcd|ppp|ampla concorrencia))?|cadastro (?:de )?reserva|cr|ac|pcd|ppp)',
    'regime': r'(?:regime(?: juridico| de contratacao)?|vinculo)',
    'workplace': r'(?:lotacao|local(?: de trabalho| de exercicio| da vaga)?|localidade|municipio(?: de lotacao)?)',
}


def vacancy_rows(page):
    """Return bounded, cell-located rows and explicit unsupported-table diagnostics."""
    if not isinstance(page, dict) or not isinstance(page.get('text'), str) or type(page.get('page')) is not int:
        raise ValueError('Vacancy tables require a physical page')
    layout = page.get('layout')
    if layout is not None and not isinstance(layout, dict):
        raise ValueError('Invalid retained layout evidence')
    tables = [] if layout is None else layout.get('tables', [])
    if not isinstance(tables, list) or len(tables) > 64:
        raise ValueError('Vacancy table count exceeds the page boundary')
    rows, issues = [], []
    if tables:
        for index, table in enumerate(tables):
            try:
                grid, locator = _docling_grid(table, index, page['page'])
            except ValueError as error:
                issues.append({'table_index': index, 'reason': str(error)})
                continue
            issues.extend({'table_index': index, 'row_index': row, 'reason': 'table_cells_overlap'} for row in locator['invalid_rows'])
            rows.extend(_vacancy_rows(grid, locator, page['text'], 0))
    else:
        for grid, locator, start in _markdown_tables(page['text']):
            rows.extend(_vacancy_rows(grid, locator, page['text'], start))
    return rows, issues


def _docling_grid(table, index, page):
    if not isinstance(table, dict) or not isinstance(table.get('data'), dict):
        raise ValueError('table_structure_unavailable')
    provenance = table.get('prov')
    if not isinstance(provenance, list) or not provenance or any(not isinstance(proof, dict) or proof.get('page_no') != page for proof in provenance):
        raise ValueError('table_page_ownership_ambiguous')
    data = table['data']
    height, width, cells = data.get('num_rows'), data.get('num_cols'), data.get('table_cells')
    if (type(height) is not int or type(width) is not int or not 2 <= height <= 1000 or not 2 <= width <= 32
            or height * width > 8192 or not isinstance(cells, list) or len(cells) > 8192):
        raise ValueError('table_dimensions_unsupported')
    grid, invalid = [[None for _ in range(width)] for _ in range(height)], set()
    for cell in cells:
        if not isinstance(cell, dict) or not isinstance(cell.get('text'), str) or len(cell['text']) > 4000:
            raise ValueError('table_cell_unreadable')
        begin, end, left, right = (cell.get(key) for key in (
            'start_row_offset_idx', 'end_row_offset_idx', 'start_col_offset_idx', 'end_col_offset_idx'))
        if any(type(value) is not int for value in (begin, end, left, right)) or not 0 <= begin < end <= height or not 0 <= left < right <= width:
            raise ValueError('table_cell_coordinates_invalid')
        for row in range(begin, end):
            for column in range(left, right):
                if grid[row][column] is not None:
                    previous = grid[row][column]
                    invalid.update(range(min(begin, previous['row']), max(end, previous['end_row'])))
                grid[row][column] = {'text': cell['text'], 'row': begin, 'column': left,
                    'end_row': end, 'end_column': right}
    for row in invalid:
        grid[row] = [None] * width
    return grid, {'format': 'docling', 'table_index': index, 'table_ref': table.get('self_ref'),
                  'provenance': provenance, 'invalid_rows': sorted(invalid)}


def _markdown_tables(text):
    lines, offset, index = text.splitlines(keepends=True), 0, 0
    while index + 1 < len(lines):
        headers, separators = _pipe_cells(lines[index]), _pipe_cells(lines[index + 1])
        if headers is None or separators is None or len(headers) != len(separators) or not all(re.fullmatch(r':?-{3,}:?', value.strip()) for value in separators):
            offset += len(lines[index])
            index += 1
            continue
        start, first = offset, index
        grid = [[{'text': value, 'row': 0, 'column': col, 'end_row': 1, 'end_column': col + 1}
                 for col, value in enumerate(headers)]]
        offset += len(lines[index]) + len(lines[index + 1])
        index += 2
        while index < len(lines):
            values = _pipe_cells(lines[index])
            if values is None or len(values) != len(headers):
                break
            row = len(grid)
            grid.append([{'text': value, 'row': row, 'column': col, 'end_row': row + 1, 'end_column': col + 1}
                         for col, value in enumerate(values)])
            offset += len(lines[index])
            index += 1
        if 2 <= len(headers) <= 32 and len(grid) <= 1000 and len(grid) * len(headers) <= 8192:
            yield grid, {'format': 'markdown', 'first_line': first + 1}, start


def _pipe_cells(line):
    if '|' not in line:
        return None
    return [cell.strip() for cell in re.split(r'(?<!\\)\|', line.strip().strip('|'))]


def _vacancy_rows(grid, locator, text, start):
    # Each row is interpreted independently. Empty cells never inherit a preceding
    # job or location; only an explicit Docling row span authorizes that inheritance.
    headers = [cell['text'] if cell is not None else '' for cell in grid[0]]
    columns = {field: [col for col, value in enumerate(headers) if re.fullmatch(pattern, normalized(_plain(value)).strip(' :'))]
               for field, pattern in HEADERS.items()}
    if len(columns['title']) != 1 or not columns['vacancies'] or any(len(columns[field]) > 1 for field in ('specialty', 'regime', 'workplace')):
        return []
    if locator['format'] == 'docling':
        anchor = text.find(headers[columns['title'][0]])
        if anchor < 0:
            return []
        start = anchor
    before = normalized(text[:start])
    vacancy = list(re.finditer(r'\b(?:quadro de (?:cargos|vagas)|cargos e vagas|das vagas|vagas oferecidas)\b', before))
    excluded = list(re.finditer(r'\b(?:conteudo programatico|programa de provas|questoes de exemplo|bibliografia)\b', before))
    if excluded and (not vacancy or excluded[-1].start() > vacancy[-1].start()):
        return []
    output = []
    for index, row in enumerate(grid[1:], 1):
        values = {field: _plain(row[cols[0]]['text']) if cols and row[cols[0]] is not None else '' for field, cols in columns.items() if field != 'vacancies'}
        counts = [row[col]['text'] for col in columns['vacancies'] if row[col] is not None]
        if not values['title'] or not any(re.fullmatch(r'\s*(?:\d+(?:\s*\+\s*CR)?|CR|cadastro (?:de )?reserva)\s*[*¹²³]*', value, re.I) for value in counts):
            continue
        if any(len(value) > 500 for value in values.values()):
            continue
        passage = '\n'.join([' | '.join(headers), ' | '.join(cell['text'] if cell is not None else '' for cell in row)])
        output.append({'fields': values, 'passage': passage, 'locator': {**locator, 'row_index': index,
            'columns': columns, 'cells': [{key: cell[key] for key in ('row', 'column', 'end_row', 'end_column')}
                                        for cell in row if cell is not None]}})
    return output


def _plain(value):
    return re.sub(r'<br\s*/?>', ' ', value, flags=re.I).replace('**', '').strip()
