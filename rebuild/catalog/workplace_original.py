"""Read the original vacancy table independently of later quota draws."""

import re

from rebuild.blind.handoff_html import normalized


_ANNEX = re.compile(r'anexo [ivxlcdm]+ [–—-] quadro geral de vagas')
_REPLACEMENT_ANNEX = re.compile(r'substituicao integral do anexo [ivxlcdm]+ [–—-] quadro geral de vagas')
_ROW = re.compile(r'^ {0,4}(\d{2,3}) {2,}\S')
_HOURS = re.compile(r'\b\d{1,3} +(?:horas|h)\b', re.I)
_TOTAL = re.compile(r'^\s*total\b(?: +-)* +(\d+)(?: +\d+){0,3}\s*$', re.I)


def _row_location(lines, index, abbreviation):
    line = lines[index]
    hours = list(_HOURS.finditer(line))
    if len(hours) != 1:
        return None
    start = hours[0].end()
    total = re.search(r' {2,}(\d{1,3})(?=\s|$)', line[start:])
    if total is None or total.start(1) < 4 or int(total[1]) == 0:
        return None
    end = start + total.start(1) - 1
    cells = [row[start:end].strip() for row in lines[index-1:index+2]]
    value = normalized(' '.join(cells))
    city = re.fullmatch(r"([a-z][a-z '-]{1,79}?)\s*/\s*([a-z])\s*([a-z])", value)
    if city is None or city[2]+city[3] != abbreviation.casefold() or ' ou ' in city[1]:
        return None
    return city[1].strip(), int(total[1])


def original_cities(pages, abbreviation, *, replacement=False):
    """Require one city per printed vacancy code and reconcile the opening's grand total."""
    lines = [line for page in pages for line in page.splitlines()]
    title = _REPLACEMENT_ANNEX if replacement else _ANNEX
    marks = [i for i, line in enumerate(lines) if title.fullmatch(normalized(line))]
    if len(marks) != 1:
        return []
    body = lines[marks[0]+1:marks[0]+401]
    header = next((i for i, line in enumerate(body[:60]) if 'local de' in normalized(line)
                   and 'carga' in normalized(line) and 'vagas' in normalized(line)), None)
    if header is None:
        return []
    total = next(((i,m) for i,line in enumerate(body[header+1:],header+1) if (m:=_TOTAL.match(line))), None)
    if total is None:
        return []
    end, footer = total
    rows = [(int(match[1]), _row_location(body,i,abbreviation)) for i in range(header+1,end)
            if (match:=_ROW.match(body[i]))]
    if not rows or [code for code,_ in rows] != list(range(1,len(rows)+1)) or any(not row for _,row in rows):
        return []
    return sorted({name for _,(name,_) in rows}) if sum(row[1] for _,row in rows) == int(footer[1]) else []
