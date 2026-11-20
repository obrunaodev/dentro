"""Resolve current department-directory membership independently from registration dates."""
from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import canonical, digest
from rebuild.listings.faculty_amendment_scope import (
    added_procedure, ancillary_statement, closing_statement, procedure_paragraph_shapes,
)
from rebuild.listings.faculty_opening_areas import exam_date_change, opening_areas, opening_status
from rebuild.listings.faculty_specialties import _POSITIVE, closed_specialties
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_court_dspace import _link, _nodes_for, _text
from rebuild.listings.range_http import MIB, Response, SourceFailure

_OPENING = re.compile(r'^edital\s+(?:n[º°o.]?\s*)?0*([1-9]\d{0,3})(?:/(20\d\d))?\s*[-–]\s*(.+?)\s*[-–]\s*publicad[oa] em (.+)$')
_EDITION = re.compile(r'\bedital\s+(?:n[º°o.]?\s*)?0*([1-9]\d{0,3})(?:/(20\d\d))?\b')
_CLOSURE = re.compile(r'\b(?:homolog\w*|cancel\w*|suspens\w*|revog\w*|anul\w*)\b')
_INTERMEDIATE = re.compile(r'\b(?:anulacao de sorteio de vagas|homologacao d[ao]s? (?:inscric\w*|isenc\w*))\b')
_ITEM = r'\d+(?:\.\s*\d+)+'
_PROCEDURE_REPLACEMENT = re.compile(
    rf'(?:no item \d+, das inscricoes, subsubitem {_ITEM}, fica alterado o periodo de '
    r'(?:inscricoes|pedido de isencao do valor de inscricao)'
    rf'|no item \d+, das provas, subitem {_ITEM}, ficam alterados os subsubitens '
    rf'{_ITEM}(?:, {_ITEM})* e {_ITEM} do resultado da prova de conhecimentos, da verificacao das modalidades '
    r'reservadas e da convocacao para a prova didatica'
    rf'|no item \d+, (?:das vagas e da reserva de vagas|da apuracao da nota final e do resultado do concurso), '
    rf'subitem {_ITEM}, fica alterada a redacao, nos seguintes termos'
    rf'|no anexo iv, titulos: quadro de pontuacoes e comprovacoes, item \d+, atividades de pesquisa, '
    rf'subitem {_ITEM}, fica alterado o ciclo da avaliacao quadrienal da capes'
    rf'|no anexo vi, atendimento especial, especializado e lactantes, item \d+, do atendimento especializado '
    rf'para pessoa candidata com tdah ou dislexia, subitem {_ITEM}, fica alterado o tempo adicional '
    r'para realizacao das provas)[.:]'
)
_PROCEDURE_ADDITION = re.compile(
    rf'(?:no item \d+, da reserva de vagas para pessoas negras [–-] pn, ficam acrescentados os subitens '
    rf'{_ITEM} a {_ITEM}|no item \d+, do provimento do cargo: nomeacao, posse e exercicio, '
    rf'fica acrescentado o subitem {_ITEM}), com a seguinte redacao:'
)
_PROCEDURE_ANNEX = re.compile(
    r'(?:no anexo iii, metodologia de distribuicao das reservas de vagas, fica acrescentado o item \d+, '
    r'relativo a equidade de genero no preenchimento das vagas pn, com a redacao constante do anexo a desta '
    r'\d+[ªa] retificacao|fica acrescentado o anexo b a presente \d+[ªa] retificacao, contendo exemplo '
    r'ilustrativo da aplicacao da metodologia, com nomes ficticios, notas simuladas e demonstracao dos '
    r'calculos de equilibrio de genero e afastamento da classificacao|no anexo iv [–-] titulos: quadro de '
    rf'pontuacoes e comprovacoes, item \d+ [–-] atividades de ensino, ficam incluidos: no subitem {_ITEM} '
    rf'[–-] atividades de orientacao academica, o limite maximo de \d+ \([a-z ]+\) pontos; imediatamente antes '
    rf'do subitem {_ITEM}, o titulo “{_ITEM}\. orientacao/coorientacao de mestrado”; e, imediatamente antes '
    rf'do subitem {_ITEM}, o titulo “{_ITEM}\. orientacao/coorientacao de doutorado”, permanecendo inalteradas '
    r'as pontuacoes individuais, os demais limites e o limite global de \d+ \([a-z ]+\) pontos do item \d+)\.'
)
_VACANCY_FIELD = re.compile(r'\b(?:vagas?|areas? de conhecimento|especialidades?|cargos?|computacao)\b')
_RESERVE_REFERENCE = re.compile(
    r'\b(?:dentro do numero de vagas ofertadas no anexo i [–-] quadro geral de vagas|regras de reserva de vagas|'
    r'(?:para o |ao )preenchimento das vagas reservadas as pessoas negras \(pn\)|requisitos para investidura no cargo|'
    r'nos departamentos e perfis de prova (?:em que houver vaga reservada pcd ou pn|'
    r'com vagas reservadas as pessoas com deficiencia [–-] pcd ou as pessoas negras [–-] pn)|'
    r'o provimento das vagas observara|a modalidade da vaga(?: a ser provida)?|metodologia de distribuicao das reservas de vagas)(?!\w)'
)
_PRESERVATION = re.compile(
    r'(?:permanecem inalteradas|ficam mantidas) as demais disposicoes(?: do edital n[º°o.]?\s*\d+/20\d\d'
    r'(?: e de suas retificacoes anteriores que nao tenham sido expressamente modificadas por este ato)?)?\.'
)
_QUALIFICATION = re.compile(
    r'no anexo i(?:, quadro geral de vagas)?, ficam alteradas a formacao academica e habilitacao minima'
    r'(?: exigida, conforme tabela capes vigente e resolucao [a-z]{2,20}/[a-z]{2,24} n[º°o.]?\s*\d+, '
    r'de \d{1,2} de [a-z]+ de 20\d\d,)? para as vagas do codigo (\d+)\.'
)
_MATERIAL = re.compile(r'\b(?:suprim\w*|exclui(?:d\w*|r)?|extin\w*|elimin\w*|cancel\w*|revog\w*|substitu\w*|'
                       r'alterad\w*)\s+(?:(?:[oa]s?|d[oa]s?|de|unic[oa]s?|tod[oa]s?|\d+)\s+)*(?:vagas?\b|'
                       r'(?:grande )?area(?:s)? de conhecimento|cargo(?:s)?\b|especialidade(?:s)?\b)')


def _section_links(reader, heading):
    positions = [i for i, n in enumerate(reader.nodes) if n['tag'] in ('h1', 'h2', 'h3')
                 and normalized(_text(n)) == heading and not _nodes_for(reader, 'a', n)
                 and not any(p['tag'] in ('a', 'nav', 'header', 'footer')
                             or 'page-header' in p['attrs'].get('class', '').split() for p in n['parents'])]
    if len(positions) != 1:
        raise SourceFailure('ongoing_roster_heading_unverified')
    start = positions[0]
    rank = reader.nodes[start]['tag'][1]
    links = []
    for node in reader.nodes[start + 1:]:
        if re.fullmatch(r'h[1-' + rank + ']', node['tag']):
            break
        if node['tag'] == 'a' and not any(p['tag'] in ('footer', 'header', 'nav') for p in node['parents']):
            links.append(node)
    return links


def roster_members(response):
    """Read unique departments from an explicitly current official directory."""
    reader = read_archive_html(response)
    members = {}
    for node in _section_links(reader, 'concursos em andamento'):
        name = normalized(_text(node))
        if not name.startswith('departamento '):
            continue
        url = _link(node, response.url, host=urlsplit(response.url).hostname)
        if urlsplit(url).query or (name in members and members[name] != url):
            raise SourceFailure('ongoing_roster_member_ambiguous')
        members[name] = url
    if not 1 <= len(members) <= 48 or len(set(members.values())) != len(members):
        raise SourceFailure('ongoing_roster_inventory_unverified')
    return members


def _member_notice(response, department, as_of):
    reader = read_archive_html(response)
    headings = {normalized(_text(n)) for n in _nodes_for(reader, 'h2')}
    owned = {h for h in headings if h == department or h.startswith(department + ' ')}
    if len(owned) != 1:
        raise SourceFailure('ongoing_department_identity_unverified')
    docs = {(_link(n, response.url), normalized(_text(n))) for n in _section_links(reader, next(iter(owned)))
            if n['attrs'].get('href') and not n['attrs']['href'].startswith(('#', 'mailto:', 'tel:'))}
    openings = set()
    for url, label in docs:
        match = _OPENING.fullmatch(label)
        if match is None or match[3] not in {department, *owned} or not urlsplit(url).path.lower().endswith('.pdf'):
            continue
        stamp = dates(match[4])
        if len(stamp) != 1:
            raise SourceFailure('ongoing_department_opening_date_unverified')
        published = stamp.pop()
        if published <= as_of.isoformat() and (not match[2] or match[2] == published[:4]):
            openings.add((match[1], published[:4], published, url))
    if len(openings) != 1:
        raise SourceFailure('ongoing_department_opening_ambiguous')
    serial, year, published, url = openings.pop()
    def belongs(label):
        return any(m[1] == serial and (not m[2] or m[2] == year) for m in _EDITION.finditer(label))
    related = sorted((link, label) for link, label in docs if belongs(label))
    if any(_CLOSURE.search(label) and not _INTERMEDIATE.search(label)
           and (belongs(label) or not _EDITION.search(label)) for _, label in docs):
        raise SourceFailure('ongoing_department_closure_unresolved')
    return serial, year, published, url, related, owned.pop()


def _amendment_preserves_areas(pages, serial, year, positive_codes):
    text = ' '.join(normalized(page) for page in pages)
    if not re.search(rf'\bedital\s+n[º°o.]?\s*0*{serial}/{year}\b', text[:6500]):
        return False
    # Anything outside the narrow, attested classes requires the revised vacancy table.
    title = rf'edital\s+n[º°o.]?\s*0*{serial}/{year}\s*[-–]\s*\d+[ªa]\s+retificacao'
    footer = re.compile(rf'{title} [-–] pagina \d+ de \d+')
    header = []
    for line in pages[0].splitlines()[:18]:
        if normalized(line):
            header.append(normalized(line))
        if re.fullmatch(title, normalized(line)):
            break
    else:
        header = []
    body = []
    for index, page in enumerate(pages):
        lines = page.splitlines()
        starts = [(i, normalized(line)) for i, line in enumerate(lines[:22]) if line.strip()]
        # Only an exact repeated running title can be removed between ONDE SE LÊ / LEIA-SE.
        if index and header and [line for _, line in starts[:len(header)]] == header:
            lines = lines[starts[len(header)-1][0]+1:]
        last = next((i for i in reversed(range(len(lines))) if lines[i].strip()), None)
        if last is not None:
            plain_number = last > 0 and not lines[last - 1].strip() and re.fullmatch(rf' {{20,}}{index + 1}\s*', lines[last])
            if plain_number or footer.fullmatch(normalized(lines[last])):
                lines = lines[:last]
        body.append('\n'.join(lines))
    clauses = re.split(r'(?m)^\s*[IVXL]+\s*[–-]\s*', '\n'.join(body))[1:]
    if not clauses:
        return False
    for clause in clauses:
        if len(clause) > 99000:
            return False
        full = normalized(clause)
        before, separator, after = full.partition('leia-se')
        heading, old_marker, original = before.partition('onde se le')
        heading = heading.strip()
        if _MATERIAL.search(full) or (separator and 'onde se le' in before
                                      and _POSITIVE.search(before.split('onde se le')[-1]) and not _POSITIVE.search(after)):
            return False
        if 'data de realizacao' in heading:
            if not exam_date_change(heading, original if old_marker else None, after if separator else None):
                return False
            continue
        if not old_marker and not separator and closing_statement(heading, _PRESERVATION):
            continue
        if not old_marker and not separator and ancillary_statement(heading):
            continue
        if old_marker and separator and _PROCEDURE_REPLACEMENT.fullmatch(heading):
            if not _procedure_replacement(heading, original, after):
                return False
            continue
        if not old_marker and not separator and _procedure_addition(heading):
            continue
        if (qualification := _QUALIFICATION.fullmatch(heading)) and int(qualification[1]) not in positive_codes:
            if not old_marker and not separator or _same_qualification_rows(clause, int(qualification[1])):
                continue
        return False
    return True


def _same_qualification_rows(text, code):
    parts = re.split(r'(?im)^\s*(?:onde se l[eê]|leia-se)\s*:?\s*$', text)
    if len(parts) != 3:
        return False
    old, new = [_qualification_table(part, code) for part in parts[1:]]
    return len(old) == 1 and old[0]['code'] == code and old == new


def _qualification_table(text, code):
    lines = text.splitlines()
    row = [i for i, line in enumerate(lines) if re.match(rf'^\s*0*{code}\s{{2,}}\S', line)]
    if len(row) != 1:
        return []
    columns = ('Formação acadêmica', 'Carga', 'Local de', 'Total de')
    offsets = [[line.index(label) for line in lines[:row[0]] if label in line] for label in columns]
    if any(len(matches) != 1 for matches in offsets):
        return []
    education, workload, location, total = (matches[0] - 2 for matches in offsets)
    if not 0 <= education < workload < location < total:
        return []
    # A continuation may use only the education and location columns, with no new operative sentences.
    tail = lines[row[0] + 1:]
    if any((line[:education] + line[workload:location] + line[total:]).strip() for line in tail):
        return []
    if any(re.search(r'\.\s+[a-z]', normalized(' '.join(line[left:right] for line in tail)))
           for left, right in ((education, workload), (location, total))):
        return []
    return opening_areas(['ANEXO I – QUADRO GERAL DE VAGAS\n' + text + '\nObservações:'])


def _procedure_addition(text):
    if _PROCEDURE_ANNEX.fullmatch(text):
        return True
    intro, marker, body = text.partition('com a seguinte redacao:')
    if not marker or not _PROCEDURE_ADDITION.fullmatch(intro + marker):
        return False
    return added_procedure([_pointer(number) for number in re.findall(_ITEM, intro)], body.strip())


def _procedure_replacement(heading, original, replacement):
    pointers = [_pointer(number) for number in re.findall(_ITEM, heading)]
    # A parent subsection may precede the individual paragraphs that are changed.
    if 'ficam alterados os subsubitens' in heading:
        pointers = pointers[1:]
    references_reserve = 'das vagas e da reserva' in heading or 'da apuracao da nota final' in heading
    matched_paragraphs = []
    for text in (original, replacement):
        paragraphs = re.split(r'\((?:…|\.\.\.)\)', text.strip(': '))
        numbers = [re.fullmatch(rf'\s*({_ITEM})\.\s+(\S.*)', paragraph) for paragraph in paragraphs if paragraph.strip()]
        if any(match is None for match in numbers) or [_pointer(match[1]) for match in numbers] != pointers:
            return False
        matched_paragraphs.append([match[2] for match in numbers])
        if references_reserve:
            text = _RESERVE_REFERENCE.sub('', text)
        if _VACANCY_FIELD.search(text):
            return False
    return procedure_paragraph_shapes(heading, *matched_paragraphs)


def _pointer(value):
    return value.replace(' ', '')


def _current_areas(fetch, member, related, pages, serial, year, deadline):
    from rebuild.listings.range_unimontes_active import _pdf
    rows = opening_areas(pages)
    status = opening_status(rows)
    changes = [(link, label) for link, label in related if 'retifica' in label or _INTERMEDIATE.search(label)
               or 'ato complementar' in label]
    if not changes:
        return status, rows, []
    tables = [link for link, label in changes if 'quadro geral de vagas consolidado' in label]
    revisions = [(int(n[1]), link) for link, label in changes if (n := re.search(r'(\d+)[ªa]\s+retificacao', label))]
    if len(tables) == 1 and revisions and len({n for n, _ in revisions}) == len(revisions):
        newest = max(revisions)[1]
        amendment, amended_sha = _pdf(fetch, member, newest, deadline)
        body = normalized(' '.join(amendment[:5])[:99000])
        if 'permanecem integralmente inalterados o anexo i' in body:
            table, table_sha = _pdf(fetch, member, tables[0], deadline)
            resolved, verified = closed_specialties(table, body, serial, year)
            if verified:
                return resolved, verified, [(newest, amended_sha), (tables[0], table_sha)]
    if status == 'eligible':
        supporting = []
        codes = {r['code'] for r in rows if _POSITIVE.search(r['area'].split('/', 1)[-1])}
        for link, label in changes:
            if not re.search(r'\d+[ªa]\s+retificacao', label):
                break
            amended, sha = _pdf(fetch, member, link, deadline)
            if not _amendment_preserves_areas(amended, serial, year, codes):
                break
            supporting.append((link, sha))
        else:
            return status, rows, supporting
    return 'unresolved', [], []


@dataclass(frozen=True)
class DepartmentOpening:
    """Hold the exact parent opening and its official department record."""

    act: dict
    member: Response
    related: list
    full_department: str


def prove_member(fetch, roster, department, member_url, institution, as_of, deadline, skip=(), *,
                 qualify_specialty=True):
    """Bind a signed permanent opening and a current official department to the same act."""
    from rebuild.listings.range_unimontes_active import _pdf
    member = fetch(member_url, parent=roster.url, limit=MIB)
    if member.url != member_url:
        raise SourceFailure('ongoing_department_redirect')
    serial, year, published, url, related, full_department = _member_notice(member, department, as_of)
    if (serial, year) in skip:
        return None
    pages, checksum = _pdf(fetch, member, url, deadline)
    first = normalized(pages[0][:14000])
    authority = [re.escape(normalized(institution[k])) for k in ('government_heading', 'name', 'heading_alias')]
    heading = re.match(rf'{authority[0]} edital de concurso publico da {authority[1]} [-–] {authority[2]} '
                       rf'n[º°o.]?\s*0*{serial}/{year}, de (\d+ de [a-z]+ de 20\d\d)', first)
    if not heading or full_department not in first or normalized(institution['permanent_declaration']) not in first:
        raise SourceFailure('ongoing_department_signed_opening_unverified')
    signed, = dates(heading[1])
    if signed > published:
        raise SourceFailure('ongoing_department_opening_date_unverified')
    facts = {'it_status': 'unresolved', 'department': department, 'department_index_url': member_url}
    supporting = _qualify_specialty(fetch, member, related, pages, serial, year, deadline, facts) if qualify_specialty else []
    issuer = institution['institution_id']
    act = {'identity': {'issuer_id': issuer, 'kind': 'edital', 'identifier': f'{serial}/{year}', 'signed_on': signed},
           'references': [], 'beneficiary': {'institution_id': issuer, 'name': institution['name'], 'level': 'state',
           'power': 'executive', 'jurisdiction_uf': institution['jurisdiction_uf'], 'jurisdiction_city': None},
           'lifecycle': 'edital_published', 'published_on': published,
           'source': {'url': url, 'document_digest': checksum, 'proof_id': digest(canonical(
               [url, checksum, member.url, digest(member.raw), facts, supporting]))}, 'facts': facts}
    validate_evidence(act)
    return DepartmentOpening(act, member, related, full_department)


def _qualify_specialty(fetch, member, related, pages, serial, year, deadline, facts):
    try:
        status, rows, supporting = _current_areas(fetch, member, related, pages, serial, year, deadline)
    except (ValueError, OSError, TimeoutError):
        # An unavailable specialty annex cannot invalidate a separately proven original.
        facts['specialty_qualification'] = 'attachment_unverified'
        return []
    if status == 'unresolved':
        facts['specialty_qualification'] = 'current_vacancy_table_unconfirmed'
    else:
        facts.update(it_status=status, specialty_table=rows)
    return supporting
