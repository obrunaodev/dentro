"""Discover additional document lists inside a previously verified event capture."""
import json
import re

from .auxiliary_api import _reject_nonfinite_constant, _unique_object
from .auxiliary_recipe_discovery import _pointer, _publication_mapping


def additional_publication_lists(descriptor, raw, anchors, headings):
    """Qualify new top-level lists against this event's literal rendered documents."""
    # Heading-bound recipes are the C09 event-discovery contract; older reviewed recipes stay fixed.
    if descriptor.get('title_binding') != 'displayed_heading':
        return []
    event = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object, parse_constant=_reject_nonfinite_constant)
    if not isinstance(event, dict) or len(event) > 128:
        raise ValueError('Captured event exceeds the bounded publication discovery scope')
    configured = ([] if descriptor.get('pending_publication_schema') is True
                  else descriptor.get('publication_pointers', [descriptor['publications_pointer']]))
    found = []
    for key, rows in sorted(event.items()):
        if not isinstance(rows, list) or not rows:
            continue
        path = _pointer(key)
        if path in configured:
            continue
        objects = [row for row in rows if isinstance(row, dict)]
        if not objects:
            if any(_is_filename(row) for row in rows):
                raise ValueError('New document list lacks publication metadata')
            continue
        if not _contains_filename(objects):
            continue
        if len(objects) != len(rows):
            raise ValueError('New publication list contains an invalid row')
        if len(rows) > 64:
            raise ValueError('New publication list exceeds its bounded row limit')
        mapping = _publication_mapping(rows, anchors, headings)
        if mapping is None:
            raise ValueError('New publication list lacks unambiguous rendered document evidence')
        found.append({'pointer': path, 'fields': {name: _pointer(value) for name, value in mapping.items()}})
    if len(configured) + len(found) > 4:
        raise ValueError('Event exceeds its bounded publication-list limit')
    return found


def _contains_filename(rows):
    for row in rows:
        if len(row) > 64:
            raise ValueError('New event row exceeds its bounded field limit')
        if any(_is_filename(value) for value in row.values()):
            return True
    return False


def _is_filename(value):
    return isinstance(value, str) and re.fullmatch(r'[^/\\]{1,512}\.(?:pdf|html?)', value, re.I) is not None
