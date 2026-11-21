"""Read one complete, captioned vacancy allocation from an owned DOU opening."""

import re

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest


_CARGOS = re.compile(r'\b[0-9]+ dos cargos (.*?)\b[0-9]+ dos requisitos para a investidura\b')
_CAPTION = re.compile(r'\b(?P<section>[0-9]+(?:\.[0-9]+){2,4}) cargo (?P<code>[1-9][0-9]{0,3}): '
                      r'(?P<title>[^:]{1,160}?)\s+-\s+especialidade:\s*(?P<specialty>.*?)'
                      r'(?=\s+[0-9]+(?:\.[0-9]+){2,4} cargo |$)')
_TABLE = re.compile(r'\b(?:[0-9]+\.){1,3}[0-9]+ as vagas estao distribuidas conforme o quadro a seguir:\s*'
                    r'cargo/especialidade lotacao vagas imediatas limite de aprovados no concurso,'
                    r'.{1,220}? ac pcd pp pi pq total ac pcd pp pi pq total (?P<rows>.*?)\s+legendas:')
_ROW = re.compile(r'(?P<label>.*?)\s*((?:[0-9]{1,5}|\*)(?:\s+(?:[0-9]{1,5}|\*)){11})(?:\s+|$)')
_ROLE = re.compile(r'^cargo ([1-9][0-9]{0,3}): (.*?)\s+-\s+especialidade:\s*(.+)$')
_LOCATION = re.compile(r'\b(?:orgao central|unidade regional) - (?:(?P<city>[a-z][a-z .\x27-]{0,79})\s*/\s*)?(?P<uf>[a-z]{2})$')
_UF_CODES = dict(zip('ro ac am rr pa ap to ma pi ce rn pb pe al se ba mg es rj sp pr sc rs ms mt go df'.split(),
                     '11 12 13 14 15 16 17 21 22 23 24 25 26 27 28 29 31 32 33 35 41 42 43 50 51 52 53'.split(),
                     strict=True))
_TI = re.compile(r'^tecnologia da informacao(?:\s+-\s+.+)?$')


def career_label(title):
    """Compare complete legal career labels, allowing an optional printed initialism."""
    return re.sub(r'\s+\([a-z][a-z0-9-]{1,12}\)$', '', normalized(title)).strip()


def _captions(text):
    sections = _CARGOS.findall(text)
    if len(sections) != 1:
        return None
    matches = list(_CAPTION.finditer(sections[0]))
    if not 1 <= len(matches) <= 30 or len(re.findall(r'\bcargo [0-9]+:', sections[0])) != len(matches):
        return None
    captions = {part['code']: (career_label(part['title']), part['specialty'].strip()) for part in matches}
    return captions if len(captions) == len(matches) else None


def _scope_rows(rows, captions):
    parsed, covered, totals = [], set(), set()
    current = None
    offset = 0
    for match in _ROW.finditer(rows):
        if match.start() != offset or len(parsed) >= 100:
            return None
        offset = match.end()
        literal = match['label'].strip()
        location = _LOCATION.search(literal)
        role = _ROLE.fullmatch(literal[:location.start()].rstrip() if location else literal)
        if role is not None:
            current, title, specialty = role.groups()
            if current in covered or captions.get(current) != (career_label(title), specialty):
                return None
            covered.add(current)
        elif not location or literal != location[0]:
            return None
        counts = [0 if token == '*' else int(token) for token in match[2].split()]
        uf = _UF_CODES.get(location['uf']) if location else None
        city = location['city'].strip() if location and location['city'] else None
        if (current is None or location is not None and uf is None or set(counts) == {0}
                or sum(counts[:5]) != counts[5] or sum(counts[6:11]) != counts[11]
                or counts[5] > counts[11] or (current, uf, city) in totals):
            return None
        totals.add((current, uf, city))
        parsed.append((current, uf, counts[5], city))
    return parsed if offset == len(rows) and covered == captions.keys() else None


def derive_allocation(article_text, reviewed_role):
    """Bind the complete opening to one legal role and its exact reviewed offering."""
    text = normalized(article_text[:100_000])
    captions, tables = _captions(text), _TABLE.findall(text)
    if captions is None or len(tables) != 1:
        return None
    rows = _scope_rows(tables[0], captions)
    roles = {title for title, _ in captions.values()}
    if rows is None or len(roles) != 1:
        return None
    code = str(reviewed_role['code'])
    role = captions.get(code)
    if role is None or role[0] != career_label(reviewed_role['title']):
        return None
    positive = _TI.fullmatch(role[1]) is not None
    places = {(uf, city) for row_code, uf, vacancies, city in rows if row_code == code and vacancies > 0}
    ufs = {uf for uf, _ in places}
    territories = sorted(ufs) if ufs and None not in ufs else None
    result = {'title': next(iter(roles)), 'vacancies': sum(row[2] for row in rows),
            'it_status': 'eligible' if positive else 'unresolved', 'workplace_ufs': territories,
            'table_digest': digest(tables[0].encode())}
    if territories and all(city for _, city in places):
        result['workplace_names'] = [{'uf': uf, 'name': city} for uf, city in sorted(places)]
    return result


def workplace_city_facts(connection, allocation):
    """Resolve a complete reviewed location set through the official IBGE registry."""
    names = allocation.get('workplace_names')
    if not names:
        return {}
    localities = connection.execute("""SELECT parent_id,ibge_code,name FROM public.dentro_iaia_geography
        WHERE level='locality' AND parent_id=ANY(%s)""",
        (sorted({'ibge:uf:' + place['uf'] for place in names}),)).fetchall()
    cities = set()
    for place in names:
        matches = {code for parent, code, name in localities
                   if parent == 'ibge:uf:' + place['uf'] and normalized(name) == place['name']}
        if len(matches) != 1:
            return {}
        cities.update(matches)
    return {'workplace_cities': sorted(cities)} if len(cities) <= 100 else {}


def reviewed_workplace_facts(connection, allocation, role):
    """Preserve the exact reviewed offering alongside its IBGE municipalities."""
    facts = workplace_city_facts(connection, allocation)
    if facts and role:
        facts['role_workplaces'] = [
            {'code': str(role['code']), 'title': role['title'], 'city': city,
             'it': allocation['it_status'] == 'eligible'} for city in facts['workplace_cities']
        ]
    return facts
