"""Reconcile complete municipal result tables against the independently admitted opening."""
import re

_ROLE = r"[a-z][a-z '-]{0,110}[a-z]"
_MONEY = r'(?:r\$ )?[\d.]+,\d{2}'
_VACANCY = r'(?:\d+(?: \+ cr)?|cr)\*?'
_TABLE = re.compile(r'^anexo [ivxlcdm]+ [-–—] cargo, vagas?, ')


def _vacancy_table(lines, start):
    end = next((i for i in range(start+1, len(lines)) if re.match(r'anexo [ivxlcdm]+ [-–—]', lines[i])), None)
    if end is None:
        return set()
    entries = lines[start+1:end]
    if entries[:4] == ['cargo', 'vagas', 'remuneracao', 'carga horariasemanal']:
        columns = [_ROLE, _VACANCY, _MONEY, r'\d+h']
    elif entries[:5] == ['cargo', 'vagas', 'carga horaria', 'requisitos', 'vencimento']:
        columns = [_ROLE, _VACANCY, r'\d+h', r'.{1,300}', _MONEY]
    else:
        return set()
    # Consume every row through the next annex. A damaged vacancy or an unknown row
    # shape must not silently shrink the universe to just the roles in the result.
    if entries and re.match(r'^\(?\*\)?\s*(?:os vencimentos|cadastro reserva)', entries[-1]):
        entries = entries[:-1]
    rows = entries[len(columns):]
    if not rows or len(rows) % len(columns):
        return set()
    roles = []
    for i in range(0, len(rows), len(columns)):
        if not all(re.fullmatch(pattern, cell) for pattern, cell in zip(columns, rows[i:])):
            return set()
        roles.append(rows[i])
    return set(roles) if len(set(roles)) == len(roles) else set()


def _opening_roles(lines):
    tables = [i for i, line in enumerate(lines) if _TABLE.match(line)]
    if tables:
        return _vacancy_table(lines, tables[0]) if len(tables) == 1 else set()
    # Some chambers enumerate the posts in the opening itself. Others enumerate
    # each function under the job-description annex and repeat them in the syllabus.
    inline = re.findall(r'para ocupar vagas de ([a-z ,\'-]+)\.', ' '.join(lines[:5]))
    if len(inline) == 1:
        roles = re.split(r', | e (?=[^,]+$)', inline[0])
        # In a comma-separated enumeration only the final conjunction separates the last two entries.
        if all(re.fullmatch(_ROLE, role) for role in roles):
            return set(roles)
    parts = '\n'.join(lines)
    annex = re.findall(r'\nanexo [li]\ndescricao sumaria dos cargos\n(.*?)\nanexo ii\nconteudos programaticos\n', parts, re.S)
    if len(annex) == 1:
        described = re.findall(r'^cargo: (' + _ROLE + r')\nfuncao:', annex[0], re.M)
        syllabus = re.findall(r'^cargo: (' + _ROLE + r')$', parts.split(annex[0], 1)[1], re.M)
        if set(described) == set(syllabus) and len(described) == annex[0].count('cargo: '):
            return set(described)
    return set()


def _table_organizer(opening, heading):
    name = heading.removeprefix('organizacao: ')
    principal, _, abbreviation = name.partition(' - ')
    if not re.fullmatch(_ROLE, principal) or not re.fullmatch(r'[a-z]{2,32}', abbreviation):
        return False
    if abbreviation == 'concursos':
        channel = r'resultados referentes a realizacao deste concurso publico serao divulgados nos sites concursos\.'+re.escape(principal)+r'\.'
        return any(re.search(channel, line) for line in opening)
    authority = r'concurso publico sera executado sob a responsabilidade da '+re.escape(principal)+r','
    return any(re.search(authority, line) and re.search(r'\b'+re.escape(abbreviation)+r'\b', line) for line in opening)


def ranked_roles(opening, lines, city):
    """Require every role and every page of the general ranking to appear in full."""
    expected = _opening_roles(opening)
    if not expected:
        return None
    if not lines[0].startswith('camara '):
        return _commission_roles(expected, lines)
    header = lines[:4]
    heading = r'homologacao do (?:resultado (?:final|definitivo) do )?concurso publico(?: \(ampla concorrencia e pcd\))?'
    if len(header) < 4 or not _table_organizer(opening, header[2]) or not re.fullmatch(heading, header[3]):
        return None
    pages = [i for i, line in enumerate(lines) if re.fullmatch(r'pagina \d+ de \d+', line)]
    if not pages or pages[-1] != len(lines)-1:
        return None
    observed = set()
    for number, (start, end) in enumerate(zip([0, *(i+1 for i in pages[:-1])], pages), 1):
        if lines[start:start+4] != header or lines[end] != f'pagina {number} de {len(pages)}':
            return None
        if end <= start+4:
            return None
        role_heading = re.compile('('+_ROLE+r') [-–—] '+re.escape(city))
        if any(role_heading.fullmatch(line) for line in lines[start+5:end]):
            return None
        role = role_heading.fullmatch(lines[start+4])
        if role:
            sample = ' '.join(lines[start+5:min(start+30, end)])
            if not re.search(r'\b(?:\d{5,10} .*?1[º°o]|1[º°o].*?classificad)', sample):
                return None
            observed.add(role[1])
        elif not observed:
            return None
    return sorted(observed) if observed == expected else None


def _commission_roles(expected, lines):
    """Read named tables with an explicit first ranking under the chamber declaration."""
    records = [i for i, line in enumerate(lines) if line.startswith('posicao n') and
               re.search(r'\bcandidato\b.*\bmedia final$', line)]
    if not records or any(i == 0 or not any(re.match(r'^1 \d{4,} ', s) for s in lines[i+1:i+4]) for i in records):
        return None
    seen = [lines[i-1] for i in records]
    return sorted(expected) if len(seen) == len(expected) and set(seen) == expected else None


def single_classification_role(opening, lines):
    """Verify the single advertised post and both of its signed final-ranking annexes."""
    posts = re.findall(r'^(.{2,110}) descricao sumaria: ', '\n'.join(opening), re.M)
    if len(posts) != 1 or not re.fullmatch(_ROLE, posts[0]):
        return None
    header = ['cargos habilitacao profissional', 'vagas', 'carga', 'horaria', 'semanal', 'vencimento', '(r$)']
    starts = [i for i in range(len(opening)) if opening[i:i+len(header)] == header]
    if len(starts) != 1 or not any(re.fullmatch(r'\d+\.\d+ cargo de nivel superior:', s) for s in opening):
        return None
    start = starts[0] + len(header)
    end = next((i for i in range(start, len(opening)) if opening[i].startswith('camara municipal ')), None)
    if end is None or opening[start] != posts[0] or not re.fullmatch(r'\d+ \d+ '+_MONEY, opening[end-1]):
        return None
    if not all(re.fullmatch(r"[a-z][a-z /,.-]+", s) for s in opening[start+1:end-1]):
        return None
    labels = [(i,s) for i,s in enumerate(lines) if s.startswith('anexo ')]
    if [s for _,s in labels] != ['anexo i – classificacao final (ampla concorrencia)',
                                'anexo ii – classificacao final (vagas pcd)']:
        return None
    for (first,_), last in zip(labels, [labels[1][0],len(lines)]):
        if (not {'inscricao','nome de identificacao','nota final','posicao l. vaga'} <= set(lines[first+1:first+10])
                or '1º' not in lines[first+1:last]):
            return None
    return posts
