"""Bind menu leaves to their own literal interpretation, independently of sibling rows."""
import hashlib
import json


def menu_row_digest(row):
    """Hash only a complete validated native menu-row interpretation."""
    required = {'native_id', 'label', 'literal', 'url', 'purpose_text', 'ancestor_labels', 'row_kind'}
    if (not isinstance(row, dict) or set(row) != required
            or any(not isinstance(row[key], str) or not row[key] for key in required - {'ancestor_labels'})
            or not isinstance(row['ancestor_labels'], list) or len(row['ancestor_labels']) > 40
            or any(not isinstance(value, str) or not value for value in row['ancestor_labels'])
            or row['row_kind'] not in ('candidate', 'navigation')):
        raise ValueError('Invalid menu-row semantic proof')
    encoded = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    if len(encoded) > 32768:
        raise ValueError('Menu-row semantic proof exceeds budget')
    return hashlib.sha256(encoded).hexdigest()
