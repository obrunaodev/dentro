"""Read the original vacancy table independently of later quota draws."""

import re

from rebuild.blind.handoff_html import normalized


_ANNEX = re.compile(r'anexo [ivxlcdm]+ [–—-] quadro geral de vagas')
_REPLACEMENT_ANNEX = re.compile(
    r'(?:substituicao integral|republicacao integral|nova redacao integral) do anexo [ivxlcdm]+ [–—-] quadro geral de vagas'
)
_PARTIAL_ANNEX = re.compile(r'(?:substituicao|republicacao) parcial do anexo i [–—-] quadro geral de vagas')
_ROW = re.compile(r'^ {0,12}(\d{1,3}) +\S')
_HOURS = re.compile(r'\b\d{1,3} +(?:horas|h)\b', re.I)
_TOTAL = re.compile(r'^\s*total\b(?: +-)* +(\d+)(?: +\d+){0,3}\s*$', re.I)
_FOUR_COUNTS = re.compile(r' {2,}(\d{1,4}) +(\d{1,4}) +(\d{1,4}) +(\d{1,4})\s*$')
_SUMMARY = re.compile(r'codigo nivel local vagas')
_STATED_TOTAL = re.compile(r'\beste edital oferta o total de (\d{1,4}) \([a-z -]+\) vagas\b')
_SUMMARY_ROW = re.compile(r"(\d{1,3}) (?:(?:[ivx]+)[ –-]+)?(?:mestre|doutor|especialista) "
                          r"([a-z][a-z '-]{1,79}?)(?:\s*/\s*([a-z]{2}))? (\d+)")
_CAMPUS = re.compile(
    r'\b\d+(?:\.\d+)*\.\s*lotacao:\s*as vagas (?:oferecidas|ofertadas) neste edital '
    r'serao lotadas (?:na|no|em) [^.!?;:]{2,240}, no campus (?:de )?(?P<city>[a-z][a-z \x27-]{1,79})\.'
)


def campus_city(pages):
    """Read an exclusive campus assignment for every vacancy in the opening."""
    matches = {match['city'].strip() for match in _CAMPUS.finditer(' '.join(normalized(page) for page in pages))}
    city = next(iter(matches)) if len(matches) == 1 else None
    return city if city and ' ou ' not in city else None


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


def _city_cell(lines, start, end, index, floor, abbreviation, quantity, *, radius=1):
    value = normalized(' '.join(row[start:end].strip() for row in lines[max(floor,index-radius):index+radius+1]))
    city = re.fullmatch(r"([a-z][a-z '-]{1,79}?)\s*/\s*([a-z])\s*([a-z])", value)
    if city is None or city[2]+city[3] != abbreviation.casefold() or ' ou ' in city[1]:
        return None
    return city[1].strip(), quantity


def _header_location(lines, header):
    location = re.search(r'\blocal(?: de)?\b',lines[header],re.I)
    if location is None:
        return None
    nearby = lines[max(0,header-2):header+4]
    left = [m.end() for line in nearby if (m:=re.search(r'\bcarg(?:a)?\b',line,re.I)) and m.end()<location.start()]
    right = [m.start() for line in nearby if (m:=re.search(r'\btot(?:a(?:l)?)?\b',line,re.I)) and m.start()>location.end()]
    return (max(left)+1,min(right)-1) if left and right else None


def _anchored_location(lines, index, abbreviation, bounds, floor):
    native = _row_location(lines,index,abbreviation,floor=floor)
    if native is not None or bounds is None:
        return native
    start, end = bounds
    quantity = re.match(r'\s*(\d{1,3})(?=\s|$)',lines[index][end:end+10])
    if quantity is None or int(quantity[1]) < 1:
        return None
    total = int(quantity[1])
    return (_city_cell(lines,start,end,index,floor,abbreviation,total)
            or _city_cell(lines,start,end,index,floor,abbreviation,total,radius=2))


def _split_heading_location(lines, index, header, abbreviation):
    location = re.search(r'\blocal\b', lines[header], re.I)
    counts = _FOUR_COUNTS.search(lines[index])
    if location is None or counts is None:
        return None
    start = max(0, location.start()-2)
    end = counts.start(1)-1
    total, pcd, pn, general = map(int, counts.groups())
    if not 6 <= end-start <= 26 or total <= 0 or total != pcd+pn+general:
        return None
    return (_city_cell(lines,start,end,index,header+1,abbreviation,total)
            or _city_cell(lines,start,end,index,header+1,abbreviation,total,radius=2))


def _table_footer(lines, start):
    for index in range(start,len(lines)):
        if footer := _TOTAL.fullmatch(lines[index]):
            return index, int(footer[1])
        if (normalized(lines[index]) == 'tota' and index+2 < len(lines)
                and normalized(lines[index+2]) == 'l' and (counts := _FOUR_COUNTS.search(lines[index+1]))
                and not normalized(lines[index+1][:counts.start(1)]).strip('- ')):
            return index, int(counts[1])
        if normalized(lines[index]) == 'observacoes:':
            break
    return None


def _stated_total_footer(body, pages, header):
    ends = [i for i,line in enumerate(body[header+1:],header+1) if normalized(line)=='observacoes:']
    stated = {int(value) for page in pages for value in _STATED_TOTAL.findall(normalized(page))}
    return (ends[0], next(iter(stated))) if ends and len(stated)==1 else None


def vacancy_rows(pages, abbreviation, *, replacement=False, partial=False, expected_codes=None):
    """Read code, city and quantity from a complete or explicitly partial vacancy annex."""
    lines = [line for page in pages for line in page.splitlines()]
    titles = (_PARTIAL_ANNEX,) if partial else (_REPLACEMENT_ANNEX, _ANNEX) if replacement else (_ANNEX,)
    marks = [i for i, line in enumerate(lines) if any(title.fullmatch(normalized(line)) for title in titles)]
    if len(marks) != 1:
        return {}
    body = lines[marks[0]+1:marks[0]+401]
    next_annex = next((i for i,line in enumerate(body) if re.match(r'^anexo ii\s*[–—-]\s*',normalized(line))), len(body))
    body = body[:next_annex]
    header = next((i for i, line in enumerate(body[:60]) if re.search(r' {2,}(?:carga +)?local\b', line, re.I)
                   and re.search(r'\bcarg(?:a)?\b',normalized(' '.join(body[max(0,i-3):i+4])))
                   and re.search(r'\b(?:codi|codig|codigo|cod)\b', normalized(' '.join(body[max(0,i-3):i+4])))), None)
    if header is None:
        return {}
    total = _table_footer(body, header+1)
    if total is None and not partial and not replacement:
        total = _stated_total_footer(body,pages,header)
    if total is None:
        return {}
    end, expected_total = total
    bounds = _header_location(body,header)
    rows = [(int(match[1]), _anchored_location(body,i,abbreviation,bounds,header+1)
             or _split_heading_location(body,i,header,abbreviation)) for i in range(header+1,end)
            if (match:=_ROW.match(body[i]))]
    codes = [code for code,_ in rows]
    if (not rows or len(set(codes)) != len(codes) or not partial and codes != (list(range(1,len(rows)+1)) if expected_codes is None else expected_codes)
            or any(not row for _,row in rows) or sum(row[1] for _,row in rows) != expected_total):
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
