"""Review official linked vacancy annexes and rectifications in publication order."""

from datetime import date
import json
import re
from urllib.parse import urlsplit

from rebuild.core.text import dates, normalized
from rebuild.catalog.workplace_original import _row_location, campus_city, vacancy_rows
from rebuild.catalog.workplace_table_proofs import qualification_rows
from rebuild.core.encoding import digest
from rebuild.listings.range_department_roster import _member_notice, roster_members
from rebuild.listings.pilot_schedule import PROFILES
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import SourceFailure
from rebuild.listings.range_unimontes_active import _archive, _department, _navigate, _pdf


_RELATED = re.compile(r'\b(?:retificacao|ato complementar|anulacao|revogacao|anexo)\b')
_REPLACE = re.compile(r'\b(?:fica (?:substituid[oa]|republicad[oa]) integralmente|fica integralmente substituid[oa])\b'
                      r'.{0,240}\b(?:anexo i\b|quadro (?:geral )?de vagas)')
_ANNEX_REFERENCE = re.compile(r'\bno anexo i [–—-] quadro geral de vagas\b.{0,160}'
                              r'\bfica substituid[oa] integralmente\b.{0,200}\banexo [a-z]\b')
_WHOLE_CITY = re.compile(r'(?:todos com lotacao em|local de atuacao:)\s+([a-z][a-z \x27-]{1,79})\s*/\s*([a-z]{2})[.,]')
_AMENDMENT = re.compile(r'^(\d+)[ªa] retificacao\b')
_WORKPLACE = re.compile(r'\b(?:lotaca\w*|locais? de (?:atuacao|exercicio|trabalho)|campus|municipio de exercicio|'
                        r'anexo i\b|quadro geral de vagas|vagas)\b')
_SAFE_DEADLINE = re.compile(r'^fica (?:reaberto|prorrogado),?(?: em carater excepcional,)? o prazo para '
                            r'(?:apresentacao de impugnacao|inscricoes)\b')
_DEADLINE_REASON = re.compile(r'^em razao da inclusao da metodologia de equidade de genero '
                              r'(?:no|para o) preenchimento das vagas reservadas[^,]{0,85}, ')
_PRESERVED_TABLE = re.compile(r'\bpermanecem (?:integralmente )?inalterados o (?:anexo i\b|quadro geral de vagas)')
_LOCATION_ACTION = re.compile(r'\b(?:altera\w*|substitui\w*|revoga\w*|anula\w*|supri\w*)\b'
                              r'.{0,65}\b(?:lotacao|locais? de (?:trabalho|atuacao|exercicio)|campus)\b')
_LOCATION_SUBJECT = re.compile(r'\b(?:lotacao|locais? de (?:trabalho|atuacao|exercicio)|campus)\b'
                               r'.{0,65}\b(?:passa a|fica alterad\w*|sera alterad\w*)\b')
_CONSOLIDATED = r'quadro geral de vagas consolidado apos o sorteio publico'
_ROW_CITY = re.compile(r'^\s*(\d{2,3}) +.*?\b\d{1,3} +(?:horas|h) +([a-z][a-z \x27-]{1,79}?)'
                       r'\s*/\s*([a-z]{2}) +([0-9]+) +([0-9]+) +([0-9]+) +([0-9]+)\s*$',re.I)
_CELL = re.compile(r"([a-z][a-z '-]{1,79}?)\s*/\s*([a-z]{2})(?=\s|$)\s*")
_DRAW_ONLY = re.compile(r'\b(?:anular|fica anulado) o resultado (?:consolidado )?do sorteio publico\b')
_PRESERVED_ORIGINAL = re.compile(
    r'\b(?:permanecem preservados os codigos de vagas|'
    r'a anulacao e a realizacao do novo sorteio nao modificam o quantitativo global\b[^.;]{0,220}\bnem os codigos)'
    r'\b[^.;]{1,420}\bos locais de atuacao\b')
_QUALIFICATION_ONLY = re.compile(
    r'^no anexo i\b.{0,190}\b(?:fica[m]? alterad[oa]s? (?:exclusivamente )?(?:a|os) '
    r'(?:formacao academica e habilitacao minima|requisitos de formacao academica)|'
    r'coluna [“"]formacao academica e habilitacao minima[^”"]*[”"].{0,55}fica alterad[oa])\b')
_VOIDED_ANNEX = re.compile(r'\b(?:fica[m]? tornad[oa]s? sem efeito|fica[m]? sem efeito|fica[m]? revogad[oa]s?)\b'
                            r'.{0,250}\banexo [a-z]\b.{0,90}\bretificacao\b')
_RESTORE_ANNEX = re.compile(r'\banexo [a-z] da (\d+)[ªa] retificacao\b.{0,170}'
                             r'\brestabelecendo-se\b.{0,120}\banteriormente vigentes?\b')
_PARTIAL_CODES = re.compile(
    r'\b(?:fica[m]? substituid[oa]s?|fica[m]? republicad[oa]s?)\s+'
    r'(?:parcialmente\s+)?(?:os? )?codigos? ((?:\d{1,3})(?:\s*(?:,|e)\s*\d{1,3})*)'
    r'\s+d[eo] anexo i\b')
_AREA_ONLY = re.compile(r'^no anexo i\b.{0,190}\bexclusivamente na coluna [“"]grande area/area de conhecimento[”"]')
_CAMPUS_CHANGE = re.compile(r'\bfica alterada a lotacao das vagas\.\s*onde se le:\s*.{0,500}?\bleia-se:\s*(.{1,450})')
_CAMPUS_REAFFIRM = re.compile(r'\binclusive a lotacao no campus (?:de )?([a-z][a-z \x27-]{1,79})[.,]')
_ACADEMIC_PROFILE = re.compile(r'\bperfis? complementares? de atuacao\b')
_PLACE_WORD = re.compile(r'\b(?:lotaca\w*|locais? de (?:atuacao|trabalho|exercicio)|campus|municipio|cidade)\b')
_PROCEDURAL = re.compile(
    r'^(?:no item \d+, (?:da reserva de vagas para pessoas negras|da apuracao da nota final|'
    r'das vagas e da reserva de vagas, subitem \d+\.\d+|do provimento do cargo: nomeacao, posse e exercicio)|'
    r'no anexo iii(?:,| [–—-]) metodologia de distribuicao das reservas de vagas|'
    r'fica acrescentado o anexo [a-z] a presente \d+[ªa] retificacao, contendo exemplo ilustrativo)'
)
_UNCHANGED_LOCATION = re.compile(r'\bsem alteracao\b[^.;]{0,160}\bda lotacao\b')


def _replacement_clause(text):
    scope = text[:25000]
    return (_REPLACE.search(scope) or _ANNEX_REFERENCE.search(scope)
            or re.search(r'\bquadro geral de vagas integralmente substituido pelo anexo [a-z] desta \d+[ªa] retificacao',scope))


def revised_campus(text):
    """Use the replacement clause, or a campus explicitly reaffirmed alongside the intact annex."""
    changed = list(_CAMPUS_CHANGE.finditer(text))
    if changed:
        return campus_city([changed[0][1]]) if len(changed)==1 else None
    if _PRESERVED_TABLE.search(text):
        named = {match[1].strip() for match in _CAMPUS_REAFFIRM.finditer(text)}
        if len(named)==1 and not _LOCATION_SUBJECT.search(text):
            return next(iter(named))
    return None


def replacement_city(text, abbreviation):
    """Read a single location expressly assigned to a full replacement vacancy table."""
    replacement = _replacement_clause(text)
    if not replacement:
        return None
    locations = {(m[1].strip(), m[2]) for m in _WHOLE_CITY.finditer(text, replacement.end())}
    if len(locations) != 1:
        return None
    city, uf = locations.pop()
    return city if uf == abbreviation.casefold() and ' ou ' not in city else None


def preserves_location(text):
    """Allow bounded deadline-only notices and hold unread or operative workplace changes."""
    lines = [normalized(line) for line in text.splitlines()]
    flat = ' '.join(lines)
    if (_PRESERVED_TABLE.search(flat) and not _replacement_clause(flat)
            and not _LOCATION_ACTION.search(flat) and not _LOCATION_SUBJECT.search(flat)):
        return True
    # A Roman numeral inside a table caption or area name cannot open an operative clause.
    clauses = [' '.join(part.split()) for part in re.split(r'(?m)^[ivxlcdm]+ *[–—-] *', '\n'.join(lines))]
    for clause in clauses[1:]:
        if not _WORKPLACE.search(clause):
            continue
        deadline = _DEADLINE_REASON.sub('',clause)
        if _SAFE_DEADLINE.match(deadline) and not re.search(
                r'\b(?:fica[m]? (?:substituid|alterad|revogad|anulad)\w*|'
                r'(?:substitui|altera|revoga|anula)[ -]+[oa]s?)\b', deadline):
            continue
        if (_QUALIFICATION_ONLY.match(clause) and not re.search(
                r'\b(?:lotaca\w*|locais? de (?:atuacao|trabalho)|campus|substituicao integral)\b', clause)):
            continue
        if (_QUALIFICATION_ONLY.match(clause) and _UNCHANGED_LOCATION.search(clause)
                and not _PLACE_WORD.search(_UNCHANGED_LOCATION.sub('',clause))):
            continue
        if re.match(r'^no anexo ii, conteudo programatico e temas das provas, fica alterado o item \d+ da bibliografia', clause) and not _LOCATION_ACTION.search(clause):
            continue
        if (_ACADEMIC_PROFILE.search(clause) and not _PLACE_WORD.search(clause)
                and re.search(r'\b(?:fica acrescentada.{0,100}a indicacao|sem alteracao dos requisitos)\b',clause)):
            continue
        if (_PROCEDURAL.match(clause) and not _replacement_clause(clause)
                and not _PLACE_WORD.search(re.sub(r'\bpermanecer em exercicio na lotacao para a qual foi nomead[oa]\b','',clause))):
            continue
        if (re.match(r'^permanecem inalterad[oa]s? (?:os quantitativos|o quantitativo)',clause)
                and not _LOCATION_ACTION.search(clause) and not _LOCATION_SUBJECT.search(clause)):
            continue
        if (_AREA_ONLY.match(clause) and re.search(
                r'\bpermanecem inalterados\b[^.]{0,310}\bo local de atuacao\b', clause)
                and not _LOCATION_ACTION.search(clause) and not _LOCATION_SUBJECT.search(clause)):
            continue
        return False
    return len(clauses) > 1 and not _WORKPLACE.search(clauses[0])


def consolidated_cities(pages, abbreviation):
    """Accept a complete consolidated table with checked codes, quota sums and city cells."""
    return _consolidated_workplaces(pages, abbreviation)[0]


def _consolidated_workplaces(pages, abbreviation):
    lines = [line for page in pages for line in page.splitlines()]
    starts = [index for index, line in enumerate(lines) if normalized(line) == _CONSOLIDATED]
    if len(starts) != 1:
        return [], {}
    table = lines[starts[0]+1:]
    footer = [(index, match) for index, line in enumerate(table)
              if (match := re.fullmatch(r'\s*Total(?: +-)* +([0-9]+) +([0-9]+) +([0-9]+) +([0-9]+)\s*', line))]
    if len(footer) != 1:
        return [], {}
    end, total = footer[0]
    rows = [line for line in table[:end] if re.match(r'^\s*\d{2,3} {2,}\S',line)]
    counts = [re.search(r' +([0-9]+) +([0-9]+) +([0-9]+) +([0-9]+)\s*$', line) for line in rows]
    if not counts or any(row is None for row in counts):
        return [], {}
    counts = [tuple(map(int,row.groups())) for row in counts]
    if ([int(line.split()[0]) for line in rows] != list(range(1,len(rows)+1))
            or any(n==0 or n!=a+b+c for n,a,b,c in counts)
            or tuple(map(int,total.groups())) != tuple(map(sum,zip(*counts)))):
        return [], {}
    positions = [index for index,line in enumerate(table[:end]) if line in rows]
    anchored = [_row_location(table,index,abbreviation) for index in positions]
    if all(anchored) and [cell[1] for cell in anchored] == [row[0] for row in counts]:
        return sorted({city for city, _ in anchored}), dict(enumerate(anchored,1))
    matches = [_ROW_CITY.fullmatch(_strip_accents(line)) for line in rows]
    if all(matches):
        if any(row[3].casefold()!=abbreviation.casefold() for row in matches):
            return [], {}
        locations = [(normalized(row[2]),counts[i][0]) for i,row in enumerate(matches)]
        return sorted({city for city,_ in locations}), dict(enumerate(locations,1))
    return _wrapped_cities(table[:end], abbreviation, len(rows)), {}


def _wrapped_cities(lines, abbreviation, expected):
    header = next(((i,m) for i,line in enumerate(lines[:20])
                   if (m:=re.search(r'(?i)\blocal de\b',line))), None)
    if header is None:
        return []
    index, location = header
    nearby = lines[max(0,index-2):index+4]
    left = [m.end() for line in nearby if (m:=re.search(r'(?i)\bcarga\b',line)) and m.end()<location.start()]
    right = [m.start() for line in nearby if (m:=re.search(r'(?i)\btotal\b',line)) and m.start()>location.end()]
    suffix = next((i for i,line in enumerate(lines[index+1:index+5],index+1)
                   if normalized(line[location.start()-2:location.end()+2])=='atuacao'), None)
    if not left or not right or suffix is None:
        return []
    # Leave space for wrapped city names beyond the narrower heading.
    start, stop = max(left)+2, min(right)-2
    material = normalized(' '.join(line[start:stop].strip() for line in lines[suffix+1:]))
    names = []
    while material and (cell:=_CELL.match(material)):
        if cell[2]!=abbreviation.casefold():
            return []
        names.append(cell[1].strip())
        material = material[cell.end():]
    return sorted(set(names)) if not material and len(names)==expected else []


def _strip_accents(value):
    # Preserve internal spacing used to separate printed table columns.
    from unicodedata import category, normalize
    return ''.join(c for c in normalize('NFD',value) if category(c)!='Mn')


def merge_vacancy_rows(current, patch, expected):
    """Replace exact existing vacancy codes when every changed row retains its quantity."""
    if (not current or not patch or patch.keys()!=expected or not expected<=current.keys()
            or any(current[code][1]!=patch[code][1] for code in expected)):
        return {}
    return current | patch


def _preserves_qualification_tables(pages, abbreviation, rows):
    parts = re.split(r'(?m)^([IVXLCDM]+ *[–—-] *)', '\n'.join(pages))
    found = False
    for index in range(2,len(parts),2):
        title = normalized(parts[index][:2000].split('ONDE SE LÊ',1)[0])
        if _QUALIFICATION_ONLY.match(title) and qualification_rows(parts[index], abbreviation, rows):
            parts[index] = 'No Anexo I, ficam alterados os requisitos de formação acadêmica.\n'
            found = True
    return found and preserves_location(''.join(parts))


def amended_names(original, documents, abbreviation, *, audit=None, original_rows=None):
    """Resolve the current vacancy evidence through replacements, partial changes and explicit restorations."""
    current = original
    rows = original_rows or {}
    original_changed = False
    revisions = {}
    last_number = None
    for _, label, _, pages in documents:
        text = ' '.join(normalized(page) for page in pages)
        voided = bool(_VOIDED_ANNEX.search(text))
        number = int(match[1]) if (match := _AMENDMENT.match(label)) else None
        before = current, rows
        if voided:
            current = []
            rows = {}
            restore = _RESTORE_ANNEX.search(text)
            if restore and int(restore[1]) == last_number and last_number in revisions:
                current, rows = revisions[last_number]
            original_changed = True
        elif 'anulacao' in label or 'revogacao' in label:
            explicitly_preserved = _DRAW_ONLY.search(text) and _PRESERVED_ORIGINAL.search(text)
            current = original if explicitly_preserved and not original_changed else []
            rows = (original_rows or {}) if current else {}
        elif partial := _PARTIAL_CODES.search(text):
            codes = {int(code) for code in re.findall(r'\d+',partial[1])}
            rows = merge_vacancy_rows(rows,vacancy_rows(pages,abbreviation,partial=True),codes)
            current = sorted({city for city,_ in rows.values()})
            original_changed = True
        elif city := revised_campus(text):
            current = [city]
            rows = {}
            original_changed |= current != original
        elif city := replacement_city(text, abbreviation):
            current = [city]
            rows = {}
            original_changed |= current != original
        elif _replacement_clause(text):
            rows = vacancy_rows(pages, abbreviation, replacement=True)
            current = sorted({city for city,_ in rows.values()})
            original_changed |= current != original
        elif 'quadro geral de vagas consolidado' in label:
            current, rows = _consolidated_workplaces(pages, abbreviation)
            original_changed |= bool(current and current != original)
        elif not (preserves_location('\n'.join(pages)) or _preserves_qualification_tables(pages,abbreviation,rows)):
            current = []
            rows = {}
            original_changed |= bool(_LOCATION_ACTION.search(text) or _LOCATION_SUBJECT.search(text)
                                     or _replacement_clause(text))
        if number is not None:
            revisions[number] = before
            last_number = number
        elif (current, rows) != before:
            last_number = None
        if audit is not None and (current != before[0] or voided or not current):
            audit.append({'publication':label, 'city_count':len(current), 'voided':voided})
    return current


def _official_index(opening, bodies, deadline, contexts):
    facts = opening['facts']
    host = urlsplit(opening['source']['url']).hostname
    if root := facts.get('department_index_url'):
        if urlsplit(root).hostname != host:
            raise SourceFailure('official_amendment_index_host_mismatch')
        fetch = OfficialFetch(root, {'hosts':[host]}, bodies, deadline, contexts=contexts)
        return fetch, fetch(root), root, facts['department']
    profiles = json.loads(PROFILES.read_bytes())['profiles'].values()
    owned = [p for p in profiles if p.get('institution',{}).get('institution_id') == opening['identity']['issuer_id']
             and p.get('protocol') == 'dated-registration-roster' and host in p['hosts']]
    if len(owned) != 1 or not facts.get('department'):
        raise SourceFailure('official_amendment_index_unavailable')
    profile, = owned
    root = profile['institution_root']
    fetch = OfficialFetch(root, profile, bodies, deadline, contexts=contexts)
    archive = _archive(fetch,root,profile['hosts'])
    roster = _navigate(fetch,archive,profile['ongoing_caption'],host)
    matches = [(name,url) for name,url in roster_members(roster).items()
               if _department(name)==_department(facts['department'])]
    if len(matches)!=1:
        raise SourceFailure('official_amendment_department_unverified')
    (name,url), = matches
    return fetch, fetch(url,parent=roster.url), url, name


def linked_documents(opening, bodies, deadline, *, contexts=None):
    """Acquire relevant PDFs from the opening's verified official department index."""
    fetch, response, root, department = _official_index(opening,bodies,deadline,contexts)
    if response.url != root:
        raise SourceFailure('official_amendment_index_redirected')
    serial, year, day, url, related, _ = _member_notice(response, department, date.today())
    if (f'{serial}/{year}', day, url) != (opening['identity']['identifier'],
                                         opening['published_on'], opening['source']['url']):
        raise SourceFailure('official_amendment_opening_mismatch')
    selected = [(link, label) for link, label in related if _RELATED.search(label)]
    if len(selected) > 18:
        raise SourceFailure('official_amendment_inventory_limit')
    documents = []
    for link, label in selected:
        stamps = dates(label)
        if len(stamps) != 1 or not day <= (stamp := next(iter(stamps))) <= date.today().isoformat():
            raise SourceFailure('official_amendment_date_unverified')
        pages, checksum = _pdf(fetch, response, link, deadline)
        text = ' '.join(normalized(page) for page in pages)
        if not re.search(rf'\bedital\s+n[º°o.]?\s*0*{serial}/{year}\b', text[:6500]):
            raise SourceFailure('official_amendment_pdf_identity_mismatch')
        documents.append((stamp, label, checksum, pages))
    ordered = sorted(documents)
    if len({stamp for stamp, _, _, _ in ordered}) != len(ordered):
        raise SourceFailure('official_amendment_publication_order_ambiguous')
    ordinals = [int(m[1]) for _, label, _, _ in ordered if (m := _AMENDMENT.search(label))]
    if ordinals != list(range(1, len(ordinals)+1)):
        raise SourceFailure('official_amendment_chain_incomplete')
    return ordered, digest(response.raw)
