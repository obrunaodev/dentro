"""Read the original vacancy table independently of later quota draws."""

import re

from rebuild.blind.handoff_html import normalized


_ANNEX = re.compile(r'anexo [ivxlcdm]+ [–—-] quadro geral de vagas')
_REPLACEMENT_ANNEX = re.compile(
    r'(?:substituicao integral|republicacao integral|nova redacao integral) do anexo [ivxlcdm]+ [–—-] quadro geral de vagas'
)
_PARTIAL_ANNEX = re.compile(r'(?:substituicao|republicacao) parcial do anexo i [–—-] quadro geral de vagas')
_ROW = re.compile(r'^ {0,12}(\d{1,3}) {2,}\S')
_HOURS = re.compile(r'\b\d{1,3} +(?:horas|h)\b', re.I)
_TOTAL = re.compile(r'^\s*total\b(?: +-)* +(\d+)(?: +\d+){0,3}\s*$', re.I)
_SUMMARY = re.compile(r'codigo nivel local vagas')
_SUMMARY_ROW = re.compile(r"(\d{1,3}) (?:(?:[ivx]+)[ –-]+)?(?:mestre|doutor|especialista) "
                          r"([a-z][a-z '-]{1,79}?)(?:\s*/\s*([a-z]{2}))? (\d+)")


def _row_location(lines, index, abbreviation, *, floor=0):
    line = lines[index]
    hours = list(_HOURS.finditer(line))
    if len(hours) != 1:
        return None
    start = hours[0].end()
    total = re.search(r' {2,}(\d{1,3})(?=\s|$)', line[start:])
    if total is None or total.start(1) < 4 or int(total[1]) == 0:
        return None
    end = start + total.start(1) - 1
    return _city_cell(lines,start,end,index,floor,abbreviation,int(total[1]))


def _city_cell(lines, start, end, index, floor, abbreviation, quantity):
    value = normalized(' '.join(row[start:end].strip() for row in lines[max(floor,index-1):index+2]))
    city = re.fullmatch(r"([a-z][a-z '-]{1,79}?)\s*/\s*([a-z])\s*([a-z])", value)
    if city is None or city[2]+city[3] != abbreviation.casefold() or ' ou ' in city[1]:
        return None
    return city[1].strip(), quantity


def _header_location(lines, header):
    location = re.search(r'\blocal de\b',lines[header],re.I)
    if location is None:
        return None
    nearby = lines[max(0,header-2):header+4]
    left = [m.end() for line in nearby if (m:=re.search(r'\bcarga\b',line,re.I)) and m.end()<location.start()]
    right = [m.start() for line in nearby if (m:=re.search(r'\btotal\b',line,re.I)) and m.start()>location.end()]
    return (max(left)+1,min(right)-1) if left and right else None


def _anchored_location(lines, index, abbreviation, bounds, floor):
    native = _row_location(lines,index,abbreviation,floor=floor)
    if native is not None or bounds is None:
        return native
    start, end = bounds
    quantity = re.match(r'\s*(\d{1,3})(?=\s|$)',lines[index][end:end+10])
    if quantity is None or int(quantity[1]) < 1:
        return None
    return _city_cell(lines,start,end,index,floor,abbreviation,int(quantity[1]))


def vacancy_rows(pages, abbreviation, *, replacement=False, partial=False):
    """Read code, city and quantity from a complete or explicitly partial vacancy annex."""
    lines = [line for page in pages for line in page.splitlines()]
    titles = (_PARTIAL_ANNEX,) if partial else (_REPLACEMENT_ANNEX, _ANNEX) if replacement else (_ANNEX,)
    marks = [i for i, line in enumerate(lines) if any(title.fullmatch(normalized(line)) for title in titles)]
    if len(marks) != 1:
        return {}
    body = lines[marks[0]+1:marks[0]+401]
    header = next((i for i, line in enumerate(body[:60]) if re.search(r'\blocal de\b', normalized(line))
                   and 'carga' in normalized(' '.join(body[max(0,i-2):i+3]))
                   and re.search(r'\b(?:codi|codig|codigo|cod\.)\b', normalized(' '.join(body[max(0,i-2):i+3])))), None)
    if header is None:
        return {}
    total = next(((i,m) for i,line in enumerate(body[header+1:],header+1) if (m:=_TOTAL.match(line))), None)
    if total is None:
        return {}
    end, footer = total
    bounds = _header_location(body,header)
    rows = [(int(match[1]), _anchored_location(body,i,abbreviation,bounds,header+1)) for i in range(header+1,end)
            if (match:=_ROW.match(body[i]))]
    codes = [code for code,_ in rows]
    if (not rows or len(set(codes)) != len(codes) or not partial and codes != list(range(1,len(rows)+1))
            or any(not row for _,row in rows) or sum(row[1] for _,row in rows) != int(footer[1])):
        return {}
    return dict(rows)


def original_cities(pages, abbreviation, *, replacement=False):
    """Return distinct cities only after the complete original vacancy table checks out."""
    return sorted({name for name,_ in vacancy_rows(pages,abbreviation,replacement=replacement).values()})


def summary_cities(pages, abbreviation):
    """Cross-check the complete code-and-city schedule against the opening annex total."""
    raw = [line for page in pages for line in page.splitlines()]
    lines = [normalized(line) for line in raw]
    openings = [index for index,line in enumerate(lines) if _ANNEX.fullmatch(line)]
    starts = [index for index,line in enumerate(lines) if _SUMMARY.fullmatch(line)]
    if len(openings) != 1 or len(starts) != 1 or openings[0] >= starts[0]:
        return []
    end = next((i for i in range(openings[0]+1, min(openings[0]+500, starts[0]))
                if re.match(r'^anexo ii\s+[–—-]\s+', lines[i])), None)
    if end is None:
        return []
    annex_totals = [_TOTAL.fullmatch(line) for line in lines[openings[0]+1:end]]
    totals = {int(m[1]) for m in annex_totals if m}
    annex_codes = [int(m[1]) for line in raw[openings[0]+1:end] if (m:=_ROW.match(line))]
    rows = []
    for line in lines[starts[0]+1:starts[0]+152]:
        if not line:
            continue
        if footer := re.fullmatch(r'total (\d+)',line):
            codes = [int(row[1]) for row in rows]
            total = int(footer[1])
            if (totals == {total} and codes and codes == annex_codes == list(range(1,len(rows)+1))
                    and total == sum(int(row[4]) for row in rows)):
                return sorted({row[2] for row in rows})
            return []
        row = _SUMMARY_ROW.fullmatch(line)
        if row is None or row[3] not in (None,abbreviation.casefold()) or int(row[4]) <= 0:
            return []
        rows.append(row)
    return []
