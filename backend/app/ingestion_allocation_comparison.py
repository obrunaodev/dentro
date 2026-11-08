"""Compare explicitly scoped vacancy quantities without deciding catalog state."""
import re

from collectors.banks import normalized


def compare_vacancy_quantities(quantity, tables):
    """Return a conservative comparison of one cited authorization and opening table."""
    if not isinstance(quantity, dict) or not isinstance(tables, list) or len(tables) > 8:
        raise ValueError('Invalid bounded allocation comparison')
    total, role = quantity.get('total'), quantity.get('role')
    if type(total) is not int or total < 1 or not isinstance(role, str) or not role.strip():
        return {'state': 'unresolved', 'reason': 'authorization_quantity_or_role_unavailable'}
    if len(tables) != 1 or not isinstance(tables[0], dict):
        return {'state': 'unresolved', 'reason': 'unique_opening_table_unavailable'}
    table = tables[0]
    rows = table.get('rows')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        return {'state': 'unresolved', 'reason': 'opening_rows_unavailable'}
    if any(not isinstance(row, dict) or type(row.get('count')) is not int or row['count'] < 0
           or not isinstance(row.get('role'), str) or not row['role'].strip() for row in rows):
        return {'state': 'unresolved', 'reason': 'opening_rows_unavailable'}
    numbers = [row.get('row') for row in rows]
    if any(type(number) is not int or number < 1 for number in numbers) or len(set(numbers)) != len(numbers):
        return {'state': 'unresolved', 'reason': 'opening_rows_ambiguous'}
    allocated = sum(row['count'] for row in rows)
    if type(table.get('total')) is not int or table['total'] != allocated:
        return {'state': 'unresolved', 'reason': 'opening_total_conflicts_with_rows'}
    expected = _role_scope(role)
    scopes = [_role_scope(row['role']) for row in rows]
    if (expected is None or any(scope is None or scope[0] != expected[0]
            or expected[1] is not None and scope[1] != expected[1] for scope in scopes)):
        return {'state': 'unresolved', 'reason': 'role_scope_not_identical'}
    return {'state': 'equal' if allocated == total else 'partial' if allocated < total else 'conflict',
            'authorized': total, 'allocated': allocated}


def _role_scope(value):
    text = normalized(value)
    text = re.sub(r'^\s*cargo\s+\d+\s*:\s*', '', text)
    parts = re.split(r'\s+[-–—]\s+especialidade\s*:', text, maxsplit=1)
    base = ' '.join(parts[0].split()).strip(' .')
    specialty = ' '.join(parts[1].split()).strip(' .') if len(parts) == 2 else None
    if not 3 <= len(base) <= 300 or specialty is not None and not 1 <= len(specialty) <= 300:
        return None
    return base, specialty
