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
    from rebuild.catalog.workplace_amendments import _replacement_clause, amended_names
    from rebuild.catalog.workplace_original import vacancy_rows
    from rebuild.catalog.workplace_table_proofs import campus_column_rows, compact_rows, replacement_uniform_rows

    names = set(_ROLE.findall('\n'.join(opening_pages)))
    if len(names) != 1:
        return None
    rows = compact_rows(opening_pages, abbreviation) or vacancy_rows(opening_pages, abbreviation)
    campus = campus_city(opening_pages)
    replacement = None
    documents, numbered = [], []
    for sequence, (identifier, pages) in enumerate(amendments, 1):
        operation = normalized(identifier)
        number = None
        if 'ato complementar do quadro de vagas' in operation:
            text = ' '.join(normalized(page) for page in pages)
            if re.search(r'nao (?:altera|modifica)\b[^.;]{1,340}locais de atuacao', text):
                continue
            label = 'quadro geral de vagas consolidado apos o sorteio publico'
        elif 'anulacao do sorteio de vagas' in operation:
            label = 'anulacao do sorteio de vagas'
        else:
            numbered.append((identifier,pages))
            expected = len(numbered)
            number = _ORDINAL.search(identifier)
            if number is None or int(number[1]) != expected:
                raise ValueError('Vacancy amendment sequence does not start at one or has a gap')
            label = f'{expected}ª retificacao'
        if number is not None:
            text = ' '.join(normalized(page) for page in pages)
            reset = replacement_uniform_rows(pages, abbreviation)
            if not reset and _replacement_clause(text):
                retired = re.findall(r'\bfica excluido o codigo (\d{1,3})\b',text[:12000])
                expected = sorted(set(rows)-set(map(int,retired))) if retired else None
                reset = vacancy_rows(pages, abbreviation, replacement=True, expected_codes=expected)
                if not reset and campus and not retired:
                    reset = campus_column_rows(pages, campus)
            if reset:
                replacement = (reset, len(documents)+1)
        documents.append((sequence,label,None,pages))
    if replacement:
        rows, start = replacement
        documents = documents[start:]
    if not rows and not campus:
        return None
    if campus and not rows and len(documents) == len(numbered):
        resolved = resolve_campus(opening_pages, numbered)
        return (resolved[0], [resolved[1]]) if resolved else None
    original = sorted({city for city, _ in rows.values()}) or [campus]
    cities = amended_names(original, documents, abbreviation, original_rows=rows)
    return (names.pop().strip(), cities) if cities else None
