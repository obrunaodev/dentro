"""Read the specialty column of an opening notice's numbered vacancy annex."""
import re

from rebuild.blind.handoff_html import normalized
from rebuild.listings.faculty_specialties import _AMBIGUOUS, _NON_IT, _POSITIVE


def opening_areas(pages):
    """Return vacancy evidence only for a uniquely bounded, balanced specialty table."""
    section = re.split(r'(?im)^\s*ANEXO I\s*[-–]\s*QUADRO GERAL DE VAGAS\s*$', '\n'.join(pages))
    if len(section) != 2:
        return []
    table = re.split(r'(?im)^\s*(?:Observações\s*:|ANEXO II\b)', section[1], maxsplit=1)
    if len(table) != 2:
        return []
    lines = table[0].splitlines()
    headers = [i for i, line in enumerate(lines) if 'Grande Área/Área de Conhecimento' in line]
    if not headers:
        return []
    groups = []
    for i, line in enumerate(lines):
        marker = re.match(r'^\s*(\d{1,3})\s{2,}', line)
        if marker is None or i <= headers[0]:
            continue
        tail = re.search(r'\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$', line)
        if tail is None or int(tail[1]) <= 0 or int(tail[1]) != sum(map(int, tail.groups()[1:])):
            return []
        # The qualification column also mentions computing degrees for non-IT roles.
        # Only the area between the vacancy code and the printed entry grade is owned by the role.
        band = lines[max(headers[0] + 1, i - 2):i + 3]
        grades = [m.start() for row in band if (m := re.search(r'\b[IVX]+\s*[-–]\s*(?:Mestre|Doutor|Especialista)\b', row, re.I))]
        if not grades:
            return []
        left, right = marker.end(1), min(grades)
        column = []
        for pos, row in enumerate(band, max(headers[0] + 1, i - 2)):
            if pos != i and re.match(r'^\s*\d{1,3}\s{2,}', row):
                continue
            piece = row[left:right].strip()
            if piece and piece.isupper() and re.fullmatch(r'[A-ZÀ-Ü\s,/&()\-]+', piece):
                column.append(piece)
        area = re.sub(r'\s*/\s*', '/', normalized(' '.join(column)))
        if not area or '/' not in area:
            return []
        groups.append({'code': int(marker[1]), 'area': area, 'vacancies': int(tail[1])})
    if not groups or len({row['code'] for row in groups}) != len(groups):
        return []
    return groups


def opening_status(areas):
    """Return an IT match only from the role's own vacancy area."""
    if any(_POSITIVE.search(row['area'].split('/', 1)[-1]) for row in areas):
        return 'eligible'
    if areas and all(_NON_IT.fullmatch(row['area']) and not _AMBIGUOUS.search(row['area']) for row in areas):
        return 'ineligible'
    return 'unresolved'
