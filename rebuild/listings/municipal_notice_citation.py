"""Read scope and opening citations from municipal gazette headings."""

import re

from rebuild.blind.handoff_html import normalized


_MARKER = r'(?:n[.]?[º°o]?[.]?\s*)?'
_HEADING = re.compile(
    r'concurso publico\s*[-–—]\s*'
    r'(?:(?P<before>[a-z][a-z0-9]{1,15})\s*[-–—]\s*)?'
    rf'edital\s+(?:(?P<after>[a-z][a-z0-9]{{1,15}})\s+)?{_MARKER}'
    r'0*(?P<number>[1-9][0-9]{0,5})\s*/\s*(?P<year>20[0-9]{2})\s*[-–—]\s*(?P<stage>.+)'
)
_STAGES = {
    'ato de nomeacao - convocacao para posse': 'appointment',
    'ato de reclassificacao': 'reclassification',
    'ato de revogacao': 'revocation',
    'torna sem efeito': 'ineffective',
    'prorrogacao do prazo de validade': 'validity_extension',
}


def opening_citation(title):
    """Identify a parent lead, preserving the cited órgão separately from the publisher."""
    match = _HEADING.fullmatch(normalized(title))
    if match is None:
        return None
    before, after, number, year, stage = match.groups()
    stage = re.sub(r'\s*[-–—]\s*', ' - ', stage)
    if (before or after) is None or before and after and before != after or stage not in _STAGES:
        return None
    return {'issuer_alias': before or after, 'number': int(number), 'year': int(year),
            'notice_kind': _STAGES[stage]}
