"""Read the specialty column of an opening notice's numbered vacancy annex."""
import re

from rebuild.blind.handoff_html import normalized
from rebuild.listings.faculty_specialties import _POSITIVE


_EXAM_DATE = re.compile(
    r'no item \d+, (?:(?:das disposicoes preliminares|dos procedimentos do concurso), '
    r'subitem (\d+(?:\.\s*\d+)*), )?fica alterada a data de realizacao da prova(?: de conhecimentos)?'
    r'(?:, nos seguintes termos)?[.:]?'
)
_EXAM_PARAGRAPH = re.compile(
    r'(?:\(…\) |\(\.\.\.\) )?(\d+(?:\.\s*\d+)+)\. a prova de conhecimentos'
    r'(?:, correspondente a prova escrita do concurso,)? sera realizada no dia \d{2}/\d{2}/20\d{2}'
    r'(?:, no turno (?:matutino|vespertino|noturno))?, em local e horario a serem divulgados por ato proprio '
    r'no sitio oficial do concurso https://((?:[a-z0-9]+(?:-[a-z0-9]+)*\.)+[a-z]{2,24})\.'
)


def exam_date_change(heading, original, replacement):
    """Qualify a complete change confined to the exam's scheduling paragraph."""
    scope = _EXAM_DATE.fullmatch(heading)
    if scope is None:
        return False
    if original is replacement is None:
        return True
    if scope[1] is None or original is None or replacement is None:
        return False
    number = scope[1].replace(' ', '')
    before, after = (_EXAM_PARAGRAPH.fullmatch(text.strip(': ')) for text in (original, replacement))
    return bool(before and after and before[1].replace(' ', '') == after[1].replace(' ', '') == number
                and before[2] == after[2])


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
        if i <= headers[0]:
            continue
        marker = re.match(r'^\s*(\d{1,3})\s{2,}', line)
        if marker is None:
            if re.match(r'^\s*\d{1,3}\s+\S', line):
                return []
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
    return 'unresolved'
