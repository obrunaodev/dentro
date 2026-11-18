"""Recover complete role totals from the allocation table in a signed DOU authorization."""

import re

from rebuild.blind.handoff_html import normalized
from rebuild.listings.range_archive import ArchiveHTML


def _label(node):
    return ' '.join(' '.join(node['text']).split())


def _allocation(rows):
    headers = [normalized(label) for label in rows[0]]
    if headers.count('cargo') != 1 or headers.count('total de vagas') != 1:
        return []
    title, total = headers.index('cargo'), headers.index('total de vagas')
    result = []
    for row in rows[1:-1]:
        if (len(row) != len(headers) or not 0 < len(row[title]) <= 160
                or normalized(row[title]) == 'total' or not re.fullmatch(r'[1-9][0-9]{0,5}', row[total])):
            return []
        result.append({'title': row[title], 'vacancies': int(row[total])})
    footer = rows[-1]
    if (not result or len(result) > 64 or len(footer) != len(headers)
            or normalized(footer[title]) != 'total' or not footer[total].isascii()
            or not footer[total].isdecimal() or sum(item['vacancies'] for item in result) != int(footer[total])
            or len({normalized(item['title']) for item in result}) != len(result)):
        return []
    return result


def authorized_roles(raw):
    """Read balanced, explicit role totals from one annex inside this article's own text."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 1024 * 1024:
        raise ValueError('Bounded original DOU HTML required')
    nodes = ArchiveHTML(raw.decode()).nodes
    body = [n for n in nodes if 'texto-dou' in n['attrs'].get('class', '').split()
            and any(p['tag'] == 'article' and p['attrs'].get('id') == 'materia' for p in n['parents'])]
    if len(body) != 1:
        return []
    inside = [n for n in nodes if any(p is body[0] for p in n['parents'])]
    headings = [i for i,n in enumerate(inside) if n['tag'] in ('p','h2','h3') and normalized(_label(n)) == 'anexo']
    if len(headings) != 1:
        return []
    annex = inside[headings[0]+1:]
    tables = [n for n in annex if n['tag'] == 'table']
    if len(tables) != 1:
        return []
    rows = {}
    for cell in annex:
        if cell['tag'] not in ('th','td') or not any(p is tables[0] for p in cell['parents']):
            continue
        row = next((p for p in reversed(cell['parents']) if p['tag'] == 'tr'), None)
        span = cell['attrs'].get('colspan','1')
        if (row is None or not re.fullmatch(r'[1-9]|1[0-6]',span) or cell['attrs'].get('rowspan','1') != '1'
                or {'colspan','rowspan'} & cell['ambiguous_attrs']):
            return []
        rows.setdefault(id(row), []).extend([_label(cell)] + [''] * (int(span)-1))
    return _allocation(list(rows.values())) if len(rows) >= 3 else []
