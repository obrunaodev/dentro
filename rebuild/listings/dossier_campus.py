"""Resolve a single named career whose edital assigns all vacancies to one campus."""

import re

from rebuild.blind.handoff_html import normalized
from rebuild.catalog.workplace_amendments import _CAMPUS_CHANGE, preserves_location, revised_campus
from rebuild.catalog.workplace_original import campus_city


_ROLE = re.compile(r'(?im)^\s*[0-9]+[.][0-9]+[.]\s*As atribui[çc][õo]es do cargo de ([^\n]{3,126}?)\s+s[aã]o as estabelecidas\b')
_ORDINAL = re.compile(r'\b([1-9]\d{0,2})[ªa] retifica', re.I)


def resolve_campus(opening_pages, amendments):
    """Check the old clause and preserve continuity through each signed amendment."""
    city = campus_city(opening_pages)
    names = set(_ROLE.findall('\n'.join(opening_pages)))
    if not city or len(names) != 1:
        return None
    for expected, (identifier, pages) in enumerate(amendments, 1):
        number = _ORDINAL.search(identifier)
        if number is None or int(number[1]) != expected:
            raise ValueError('Campus amendment sequence does not start at one or has a gap')
        text = ' '.join(normalized(page) for page in pages)
        updated = revised_campus(text)
        if change := _CAMPUS_CHANGE.search(text):
            if not updated or campus_city([text[change.start():change.start(1)]]) != city:
                raise ValueError('Campus correction does not match the previous operative clause')
            city = updated
        elif updated:
            if updated != city:
                raise ValueError('Campus reaffirmation disagrees with the previous assignment')
        elif not preserves_location('\n'.join(pages)):
            raise ValueError('Campus assignment is unresolved after amendment')
    return names.pop().strip(), city


def resolve_department_places(opening_pages, amendments, abbreviation):
    """Bind verified complete vacancy tables to the one named career in an approved opening."""
    from rebuild.catalog.workplace_amendments import amended_names
    from rebuild.catalog.workplace_original import vacancy_rows

    names = set(_ROLE.findall('\n'.join(opening_pages)))
    if len(names) != 1:
        return None
    rows = vacancy_rows(opening_pages, abbreviation)
    if campus_city(opening_pages) and not rows:
        resolved = resolve_campus(opening_pages, amendments)
        return (resolved[0], [resolved[1]]) if resolved else None
    if not rows:
        return None
    documents = []
    for expected, (identifier, pages) in enumerate(amendments, 1):
        number = _ORDINAL.search(identifier)
        if number is None or int(number[1]) != expected:
            raise ValueError('Vacancy amendment sequence does not start at one or has a gap')
        documents.append((expected, f'{expected}ª retificacao', None, pages))
    cities = amended_names(sorted({city for city, _ in rows.values()}),
                           documents, abbreviation, original_rows=rows)
    return (names.pop().strip(), cities) if cities else None
