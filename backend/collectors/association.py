"""Keep a diary act's concurso identity separate from an institution's other publications."""

import re

from .banks import normalized


def notice_references(text):
    """Read explicit edital/concurso number-year references without interpreting full dates as IDs."""
    text = ' '.join(normalized(text).split())
    pattern = (r'\b(?:edital|concurso(?:\s+publico)?)\b'
               r'(?:(?!\b(?:lei|decreto|portaria|resolucao|processo sei)\b).){0,100}?'
               r'(?<![\d/])(\d{1,4})\s*/\s*(20\d{2})\b')
    return list(dict.fromkeys(f'{int(number)}/{year}' for number, year in re.findall(pattern, text)))


def expected_notices(context):
    """Use only notice identifiers observed in the originating act."""
    if not context or context.get('relationship') in ('same_contest', 'similar'):
        return []
    entries = context.get('notice_identifiers', context.get('diary_origin', {}).get('notice_identifiers', []))
    result = []
    for item in entries:
        match = re.fullmatch(r'(\d{1,4})/(\d{4}|\d{2})', str(item.get('identifier', '')))
        if match:
            number, year = match.groups()
            result.append(f'{int(number)}/{"20" + year if len(year) == 2 else year}')
    return list(dict.fromkeys(result))


def link_association(label, context):
    """Separate explicitly different editions and archives before adding URLs to a work queue."""
    expected = expected_notices(context)
    if not expected:
        return None
    text = normalized(label)
    observed = notice_references(label)
    governed = re.findall(r'\b(?:regido|regulado|referente|relativo)\b.{0,55}\bedital\s*'
                          r'(?:de abertura\s*)?(?:n[.oº° ]*)?(\d+)\s*/\s*(20\d{2})\b', ' '.join(text.split()))
    if governed and {f'{int(number)}/{year}' for number, year in governed} == set(expected) and len(expected) == 1:
        return None
    reason = None
    if re.search(r'concursos?.{0,40}(?:encerrad|anteriores|historico|realizad)|arquivo.{0,30}concursos?', text):
        reason = 'institution_archive'
    elif observed and not set(expected) & set(observed):
        reason = 'different_notice'
    elif not observed:
        years = set(re.findall(r'\b20\d{2}\b', label))
        if years and not years & {identifier.split('/')[1] for identifier in expected}:
            reason = 'different_publication_year'
    return {'status': reason, 'expected': expected, 'observed': observed,
            'basis': 'link_context'} if reason else None


def document_association(document, context):
    """Quarantine a different opening or unverified PDF without changing its archived evidence."""
    expected = expected_notices(context)
    if not expected:
        return None
    pdf = document.get('media_type') == 'application/pdf'
    if pdf:
        text = document['pages'][0]['text'][:2000] if document.get('pages') else ''
    else:
        text = '\n'.join(document.get('headings', []))
    observed = notice_references(text)
    governed = re.findall(r'\b(?:regido|regulado|referente|relativo)\b.{0,55}\bedital\s*'
                          r'(?:de abertura\s*)?(?:n[.oº° ]*)?(\d+)\s*/\s*(20\d{2})\b',
                          ' '.join(normalized(text).split()))
    matched = ({f'{int(number)}/{year}' for number, year in governed} == set(expected) and len(expected) == 1
               if governed else observed and (observed[0] in expected if pdf else bool(set(expected) & set(observed))))
    if matched:
        return {'status': 'matched_notice', 'expected': expected, 'observed': observed,
                'basis': 'document_header'}
    if observed or pdf:
        return {'status': 'mismatched_notice' if observed else 'unconfirmed_notice',
                'expected': expected, 'observed': observed, 'basis': 'document_header'}
    return None
