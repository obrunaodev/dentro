"""Infer a finite event recipe from an observed page, script and captured response."""
import base64
import json
import re
from urllib.parse import unquote, urlsplit

from .auxiliary_event_records import _Anchors
from .document_html import DocumentHTML


def infer_event_mapping(page_url, dom, report):
    """Return unambiguous JSON pointers supported by the captured event DOM."""
    if not isinstance(page_url, str) or not isinstance(dom, bytes) or not isinstance(report, dict):
        raise ValueError('Invalid observed event mapping')
    from .auxiliary_api import _unique_object, _reject_nonfinite_constant
    event = json.loads(base64.b64decode(report['event']['body_base64'], validate=True).decode(),
                       object_pairs_hook=_unique_object, parse_constant=_reject_nonfinite_constant)
    if not isinstance(event, dict) or len(event) > 128:
        raise ValueError('Event response must be one bounded object')
    route = urlsplit(page_url).path.rstrip('/').rsplit('/', 1)[-1]
    keys = [key for key, value in event.items() if isinstance(value, str) and value.lower() == route.lower()]
    if len(keys) != 1 or not route.isascii():
        raise ValueError('Event route discriminator is missing or ambiguous')
    parsed = DocumentHTML()
    parsed.feed(dom.decode('utf-8', errors='strict'))
    route_token = re.sub(r'[^a-z0-9]', '', route.lower())
    titles = [(key, value) for key, value in event.items() if isinstance(value, str) and value.strip()
              and value.strip() in parsed.headings
              and re.sub(r'[^a-z0-9]', '', value.lower()) == route_token]
    if not titles or len({value for _, value in titles}) != 1:
        raise ValueError('Event title is not uniquely displayed in the rendered page')
    # Equivalent title fields currently display the same value; the choice never grants identity.
    title_key = sorted(key for key, _ in titles)[0]
    anchors = _Anchors()
    anchors.feed(dom.decode('utf-8', errors='strict'))
    matches = []
    for key, rows in event.items():
        if isinstance(rows, list) and 1 <= len(rows) <= 64 and all(isinstance(row, dict) for row in rows):
            candidate = _publication_mapping(rows, anchors.rows, parsed.headings)
            if candidate is not None:
                matches.append((key, candidate))
    if not matches and any(isinstance(value, list) for value in event.values()) and all(
            not value for value in event.values() if isinstance(value, list)):
        event_key = event[keys[0]]
        return {'route_key': route, 'event_key': event_key,
            'event_key_comparison': 'exact' if event_key == route else 'ascii_casefold',
            'event_key_pointer': _pointer(keys[0]), 'title_pointer': _pointer(title_key),
            'publications_pointer': None, 'publication_fields': None, 'pending_publication_schema': True}
    if not 1 <= len(matches) <= 4 or any(fields != matches[0][1] for _, fields in matches):
        raise ValueError('Event publication fields are missing or ambiguous')
    if sum(len(event[key]) for key, _ in matches) > 128:
        raise ValueError('Event publication lists exceed the bounded inventory')
    names = [row[fields['file_literal']] for key, fields in matches for row in event[key]]
    if len(set(names)) != len(names):
        raise ValueError('Event publication lists repeat a filename')
    matches.sort(key=lambda item: item[0])
    key, fields = matches[0]
    pointers = [_pointer(name) for name, _ in matches]
    event_key = event[keys[0]]
    comparison = 'exact' if event_key == route else 'ascii_casefold'
    return {'route_key': route, 'event_key': event_key, 'event_key_comparison': comparison,
        'event_key_pointer': _pointer(keys[0]), 'title_pointer': _pointer(title_key),
        'publications_pointer': _pointer(key), 'publication_fields': {name: _pointer(value) for name, value in fields.items()},
        **({'publication_pointers': pointers} if len(pointers) > 1 else {})}


def _publication_mapping(rows, anchors, headings):
    if any(len(row) > 64 for row in rows):
        return None
    common = set.intersection(*(set(row) for row in rows))
    candidates = []
    for filename in common:
        if not all(isinstance(row[filename], str) and re.fullmatch(r'[^/\\]{1,512}\.(?:pdf|html?)', row[filename], re.I)
                   for row in rows):
            continue
        for title in common - {filename}:
            if not all(isinstance(row[title], str) and row[title].strip() for row in rows):
                continue
            if all(sum(unquote(urlsplit(anchor['href']).path.rsplit('/', 1)[-1]) == row[filename]
                       and anchor['title'] == ' '.join(row[title].split()) for anchor in anchors if anchor['href']) == 1
                   for row in rows):
                candidates.append((filename, title))
    dates = [key for key in common if all(isinstance(row[key], str) and row[key].strip() in headings for row in rows)]
    if len(candidates) != 1 or len(dates) != 1:
        return None
    filename, title = candidates[0]
    if dates[0] in (filename, title):
        return None
    return {'file_literal': filename, 'title': title, 'date_literal': dates[0]}


def _pointer(key):
    if not isinstance(key, str) or not key or len(key) > 120:
        raise ValueError('Invalid observed event field')
    return '/' + key.replace('~', '~0').replace('/', '~1')
