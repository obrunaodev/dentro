"""Read independently checked workplace rows from official table layouts."""

import re

from rebuild.blind.handoff_html import normalized
from rebuild.catalog.workplace_original import _ANNEX, _ROW, _TOTAL, _row_location


_COMPACT = 'codigo nivel de ingresso local de atuacao total de vagas'
_CITY_ROW = re.compile(r"(\d{1,3}) [ivx]+ [–-] (?:mestre|doutor|especialista) "
                       r"([a-z][a-z '-]{1,79})/([a-z]{2}) (\d+)")
_HEADER = re.compile(r'^\s*Código\b.*?(?P<city>Lotação)\s+(?P<total>Vagas)\s+(?P<quota>PcD)\s+PN\s+AC\s*$', re.I)
_REPLACED = 'nova redacao integral do anexo i – quadro geral de vagas'
_REBASE = re.compile(r'fica substituido integralmente o anexo i pelo anexo [a-z] desta '
                    r'\d+[ªa] retificacao, com (\d+) \([a-z ]+\) vagas distribuidas entre '
                    r"(\d+) \([a-z ]+\) codigos, todos com lotacao em ([a-z][a-z '-]+)/([a-z]{2}),")


def compact_rows(pages, uf):
    """Require the compact schedule to agree with the original annex codes and total."""
    lines = [line for page in pages for line in page.splitlines()]
    titles = [i for i,line in enumerate(lines) if _ANNEX.fullmatch(normalized(line))]
    headers = [i for i,line in enumerate(lines) if normalized(line) == _COMPACT]
    if len(titles) != 1 or len(headers) != 1 or titles[0] >= headers[0]:
        return {}
    primary = lines[titles[0]+1:titles[0]+400]
    for end,line in enumerate(primary):
        total = _TOTAL.fullmatch(line)
        if total:
            break
    else:
        return {}
    codes = [int(match[1]) for line in primary[:end] if (match:=_ROW.match(line))]
    rows = {}
    for line in lines[headers[0]+1:headers[0]+100]:
        value = normalized(line)
        if footer := re.fullmatch(r'total (\d+)', value):
            return rows if (list(rows) == codes == list(range(1,len(rows)+1))
                            and int(footer[1]) == int(total[1]) == sum(qty for _,qty in rows.values())) else {}
        match = _CITY_ROW.fullmatch(value)
        if not match or match[3] != uf.casefold() or int(match[1]) in rows or not int(match[4]):
            return {}
        rows[int(match[1])] = (match[2],int(match[4]))
    return {}


def _replacement_page(lines, header):
    city, total, quota = (header.start(key) for key in ('city','total','quota'))
    rows = []
    for index,line in enumerate(lines):
        if re.match(r'^\s*total\s{2,}', line, re.I):
            value = line[total-2:quota-2].strip()
            return rows, int(value) if value.isdigit() else 0
        if not (code := re.match(r'^ {0,8}(\d{2,3})(?:\s|$)', line)):
            continue
        value = line[total-2:quota-2].strip()
        location = normalized(' '.join(item[city-3:total-2].strip()
                                      for item in lines[max(0,index-1):index+2]))
        if not value.isdigit() or not int(value):
            return [], 0
        rows.append((int(code[1]),location,int(value)))
    return rows,None


def replacement_uniform_rows(pages, uf):
    """Verify a full single-city replacement against its own declared codes and quantity."""
    clauses = list(_REBASE.finditer(' '.join(normalized(page) for page in pages)))
    if len(clauses) != 1 or clauses[0][4] != uf.casefold():
        return {}
    qty,codes = map(int,clauses[0].groups()[:2])
    city = clauses[0][3]
    rows, active = [], False
    for page in pages:
        lines = page.splitlines()
        active |= any(normalized(line) == _REPLACED for line in lines)
        if not active:
            continue
        headers = [(i,m) for i,line in enumerate(lines) if (m:=_HEADER.fullmatch(line))]
        if len(headers) != 1:
            return {}
        i,header = headers[0]
        batch,total = _replacement_page(lines[i+1:],header)
        rows.extend(batch)
        if total is not None:
            return {code:(city,n) for code,_,n in rows} if (
                [code for code,_,_ in rows] == list(range(1,codes+1))
                and {location for _,location,_ in rows} == {city+'/'+uf.casefold()}
                and sum(n for _,_,n in rows)==qty==total) else {}
    return {}


def qualification_rows(section, uf, current):
    """Verify that a qualification-only before/after table preserves every listed city and count."""
    sections = re.split(r'(?im)^\s*(?:onde se l[eê]|leia-se):\s*$', section)
    if len(sections) != 3 or not current:
        return False
    stated = re.search(r'\bcodigos? ((?:\d{1,3})(?:\s*(?:,|e)\s*\d{1,3})*)\s*[.]',
                       normalized(sections[0]))
    if stated is None:
        return False
    expected = {int(code) for code in re.findall(r'\d+',stated[1])}
    tables = []
    for block in sections[1:]:
        lines = block.splitlines()
        entries = [(int(match[1]),_row_location(lines,i,uf)) for i,line in enumerate(lines)
                   if (match:=re.match(r'^ {0,12}(\d{2,3}) {2,}',line))]
        if set(dict(entries)) != expected or len(dict(entries)) != len(entries) or any(
                value is None or current.get(code)!=value for code,value in entries):
            return False
        tables.append(dict(entries))
    return tables[0] == tables[1]


def campus_column_rows(pages, campus):
    """Verify an entire table of unqualified cities against the opening's exclusive campus."""
    lines = [line for page in pages for line in page.splitlines()]
    starts = [index for index,line in enumerate(lines) if _ANNEX.fullmatch(normalized(line))]
    if len(starts) != 1:
        return {}
    table = lines[starts[0]+1:starts[0]+140]
    headers = [(i,m) for i,line in enumerate(table) if (m:=re.search(
        r'(?P<city>Local de)\s+(?P<total>Total)\s+(?P<quota>Vagas)',line,re.I))
        and re.match(r'^\s*Código\b',line,re.I)]
    if len(headers) != 1:
        return {}
    start,header=headers[0]
    city,total,quota = (header.start(key) for key in ('city','total','quota'))
    rows = {}
    for line in table[start+1:]:
        if footer := _TOTAL.fullmatch(line):
            return rows if (list(rows)==list(range(1,len(rows)+1))
                            and sum(qty for _,qty in rows.values())==int(footer[1])) else {}
        if match := _ROW.match(line):
            code = int(match[1])
            qty = line[total-2:quota-2].strip()
            place = normalized(line[city-2:total-2])
            if not qty.isdigit() or not int(qty) or place != campus or code in rows:
                return {}
            rows[code] = (place,int(qty))
    return {}
