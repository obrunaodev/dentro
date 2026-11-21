"""Read allocation-unit labels from a published vacancy-choice table."""

import re

from rebuild.blind.handoff_html import normalized


_ANNEX = re.compile(r'^anexo [ivxlcdm]+$')
_ROLE = re.compile(r'^(.+?) com formacao em (.+)$')
_ROW = re.compile(r'^\s*\.?(.*?)\s+\.\d{12}\s+\.[a-z]+\s+\.\d+\s+'
                  r'\.(?:\d+ª|nao fez escolha)\s+\.aps\s+(.+)$')


def choice_units(pages, regions):
    """Return specialty/region/unit tuples without retaining candidate identifiers."""
    known_regions = {normalized(region) for region in regions}
    result = set()
    heading, region, state = None, None, 'outside'
    for page in pages:
        for line in page.splitlines():
            text = normalized(line)
            if _ANNEX.fullmatch(text):
                heading, region, state = None, None, 'annex'
            elif state == 'annex' and text == 'escolha de lotacao':
                state = 'title'
            elif state == 'title' and (heading := _ROLE.fullmatch(text)):
                state = 'table'
            elif state == 'table' and (row := _ROW.fullmatch(text)):
                leading, boundary, _ = row[1].strip().partition('.')
                if boundary and leading.strip():
                    # A new, unknown printed region closes the previously established region.
                    explicit = leading.strip()
                    region = explicit if explicit in known_regions else None
                if region:
                    result.add((heading[1], heading[2], region, row[2]))
            elif text.startswith('* considerando'):
                state = 'outside'
    return sorted(result)
