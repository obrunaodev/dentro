"""Classify exact faculty vacancy areas only after closing the consolidated table."""
import re

from rebuild.blind.handoff_html import normalized

_ROW = re.compile(r'^(?P<indent> *)(?P<code>[0-9]{3}) +.*?(?P<level>[IVX]+ *[-–] *'
                  r'(?:Mestre|Doutor|Especialista)) .+? +(?P<total>[0-9]+)'
                  r' +(?P<pcd>[0-9]+) +(?P<pn>[0-9]+) +(?P<general>[0-9]+) *$', re.I)
_POSITIVE = re.compile(r'\b(?:ciencia da computacao|ciencias da computacao|tecnologia da informacao|'
                       r'sistemas de informacao|engenharia de computacao|engenharia da computacao|'
                       r'engenharia de software|informatica|ciencia de dados|seguranca da informacao|inteligencia artificial)\b')
_NON_IT = re.compile(r'^(?:ciencias da saude|ciencias biologicas|ciencias agrarias|linguistica,? letras e artes)/'
                     r'[a-z][a-z ,/-]{2,95}$')
_AMBIGUOUS = re.compile(r'\b(?:interdisciplinar|tecnologia|software|computacion\w*|digitais?|dados|informac\w*|automacao)\b')


def closed_specialties(pages, correction, serial, year):
    """Return conservative IT status plus cited rows when exact authoritative totals close."""
    amended = re.search(rf'permanecem integralmente inalterados o anexo i [–-] quadro geral de vagas, '
                        r'consolidado pelo ato complementar n[º°o.]?\s*(\d+)/(20\d\d).{1,170}?',
                        correction)
    totals = re.search(r'com ([0-9]+) \([a-z ]+\) vagas distribuidas entre os codigos ([0-9]{3}) a ([0-9]{3})', correction)
    contents = normalized(' '.join(pages[:4]))
    if (amended is None or totals is None
            or not re.search(rf'edital n[º°o.]?\s*0*{serial}/{year}\b', contents[:2500])
            or not re.search(rf'ato complementar n[º°o.]?\s*0*{int(amended[1])}/{amended[2]}\b', contents[:2500])):
        return 'unresolved', []
    body = '\n'.join(pages)
    parts = re.split(r'(?im)^ *QUADRO GERAL DE VAGAS CONSOLIDADO APÓS O SORTEIO PÚBLICO *$', body)
    if len(parts) != 2 or 'Grande Área/Área de' not in parts[1][:2000]:
        return 'unresolved', []
    lines = parts[1].splitlines()
    extracted = {}
    for index, line in enumerate(lines):
        row = _ROW.fullmatch(line)
        if row is None:
            continue
        code = int(row['code'])
        values = tuple(int(row[key]) for key in ('total', 'pcd', 'pn', 'general'))
        if min(values) < 0 or values[0] != sum(values[1:]) or code in extracted:
            return 'unresolved', []
        left, right = row.end('code') + 3, row.start('level')
        nearby = [member for offset, member in enumerate(lines[max(0, index-1):index+2], max(0, index-1))
                  if offset == index or not re.match(r'^\s*(?:[0-9]{3}\b|Total\b)', member)]
        specialty = normalized(' '.join(member[left:right] for member in nearby))
        specialty = re.sub(r'\s*/\s*', '/', specialty).strip()
        extracted[code] = (specialty, values, line.strip())
    total, first, last = map(int, totals.groups())
    footer = re.findall(r'(?m)^ *Total +([0-9]+) +([0-9]+) +([0-9]+) +([0-9]+) *$', parts[1])
    if (not first <= last <= 999 or set(extracted) != set(range(first, last + 1)) or len(footer) != 1
            or tuple(map(int, footer[0])) != tuple(map(sum, zip(*(row[1] for row in extracted.values()))))
            or int(footer[0][0]) != total):
        return 'unresolved', []
    specialties = [row[0] for row in extracted.values()]
    if any(_POSITIVE.search(area) for area in specialties):
        state = 'eligible'
    elif all(_NON_IT.fullmatch(area) and not _AMBIGUOUS.search(area) for area in specialties):
        state = 'ineligible'
    else:
        return 'unresolved', []
    return state, [{'code': code, 'area': row[0], 'literal': row[2]} for code, row in extracted.items()]
