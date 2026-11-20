"""Review official linked vacancy annexes and rectifications in publication order."""

from datetime import date
import json
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.catalog.workplace_original import original_cities
from rebuild.institutions.source import digest
from rebuild.listings.range_department_roster import _member_notice, roster_members
from rebuild.listings.pilot_schedule import PROFILES
from rebuild.listings.range_http import OfficialFetch, SourceFailure
from rebuild.listings.range_unimontes_active import _archive, _department, _navigate, _pdf


_RELATED = re.compile(r'\b(?:retificacao|ato complementar|anulacao|revogacao|anexo)\b')
_REPLACE = re.compile(r'\b(?:fica substituid[oa] integralmente|fica integralmente substituid[oa])\b'
                      r'.{0,125}\b(?:anexo i\b|quadro (?:geral )?de vagas)')
_WHOLE_CITY = re.compile(r'(?:todos com lotacao em|local de atuacao:)\s+([a-z][a-z \x27-]{1,79})\s*/\s*([a-z]{2})[.,]')
_AMENDMENT = re.compile(r'^(\d+)[ªa] retificacao\b')
_WORKPLACE = re.compile(r'\b(?:lotaca\w*|locais? de (?:atuacao|exercicio|trabalho)|campus|municipio de exercicio|'
                        r'anexo i\b|quadro geral de vagas|vagas)\b')
_SAFE_DEADLINE = re.compile(r'^fica (?:reaberto|prorrogado),?(?: em carater excepcional,)? o prazo para '
                            r'(?:apresentacao de impugnacao|inscricoes)\b')
_PRESERVED_TABLE = re.compile(r'\bpermanecem integralmente inalterados o (?:anexo i\b|quadro geral de vagas)')
_LOCATION_ACTION = re.compile(r'\b(?:altera\w*|substitui\w*|revoga\w*|anula\w*|supri\w*)\b'
                              r'.{0,65}\b(?:lotacao|locais? de (?:trabalho|atuacao|exercicio)|campus)\b')
_LOCATION_SUBJECT = re.compile(r'\b(?:lotacao|locais? de (?:trabalho|atuacao|exercicio)|campus)\b'
                               r'.{0,65}\b(?:passa a|fica alterad\w*|sera alterad\w*)\b')
_CONSOLIDATED = r'quadro geral de vagas consolidado apos o sorteio publico'
_ROW_CITY = re.compile(r'^\s*(\d{2,3}) +.*?\b\d{1,3} +(?:horas|h) +([a-z][a-z \x27-]{1,79}?)'
                       r'\s*/\s*([a-z]{2}) +([0-9]+) +([0-9]+) +([0-9]+) +([0-9]+)\s*$',re.I)
_CELL = re.compile(r"([a-z][a-z '-]{1,79}?)\s*/\s*([a-z]{2})(?=\s|$)\s*")
_DRAW_ONLY = re.compile(r'\banular o resultado consolidado do sorteio publico\b')
_PRESERVED_ORIGINAL = re.compile(r'\bpermanecem preservados os codigos de vagas\b[^.;]{1,420}\bos locais de atuacao\b')


def replacement_city(text, abbreviation):
    """Read a single location expressly assigned to a full replacement vacancy table."""
    replacement = _REPLACE.search(text[:25000])
    if not replacement:
        return None
    locations = {(m[1].strip(), m[2]) for m in _WHOLE_CITY.finditer(text, replacement.end())}
    if len(locations) != 1:
        return None
    city, uf = locations.pop()
    return city if uf == abbreviation.casefold() and ' ou ' not in city else None


def preserves_location(text):
    """Allow bounded deadline-only notices and hold unread or operative workplace changes."""
    if (_PRESERVED_TABLE.search(text) and not _REPLACE.search(text)
            and not _LOCATION_ACTION.search(text) and not _LOCATION_SUBJECT.search(text)):
        return True
    clauses = re.split(r'\b[ivxlcdm]+\s*[–—-]\s+', text)
    for clause in clauses[1:]:
        if not _WORKPLACE.search(clause):
            continue
        if _SAFE_DEADLINE.match(clause) and not re.search(
                r'\b(?:substitui\w*|altera\w*|revoga\w*|anula\w*)\b', clause):
            continue
        return False
    return len(clauses) > 1 and not _WORKPLACE.search(clauses[0])


def consolidated_cities(pages, abbreviation):
    """Accept a complete consolidated table with checked codes, quota sums and city cells."""
    lines = [line for page in pages for line in page.splitlines()]
    starts = [index for index, line in enumerate(lines) if normalized(line) == _CONSOLIDATED]
    if len(starts) != 1:
        return []
    table = lines[starts[0]+1:]
    footer = [(index, match) for index, line in enumerate(table)
              if (match := re.fullmatch(r'\s*Total(?: +-)* +([0-9]+) +([0-9]+) +([0-9]+) +([0-9]+)\s*', line))]
    if len(footer) != 1:
        return []
    end, total = footer[0]
    rows = [line for line in table[:end] if re.match(r'^\s*\d{2,3} {2,}\S',line)]
    counts = [re.search(r' +([0-9]+) +([0-9]+) +([0-9]+) +([0-9]+)\s*$', line) for line in rows]
    if not counts or any(row is None for row in counts):
        return []
    counts = [tuple(map(int,row.groups())) for row in counts]
    if ([int(line.split()[0]) for line in rows] != list(range(1,len(rows)+1))
            or any(n==0 or n!=a+b+c for n,a,b,c in counts)
            or tuple(map(int,total.groups())) != tuple(map(sum,zip(*counts)))):
        return []
    matches = [_ROW_CITY.fullmatch(_strip_accents(line)) for line in rows]
    if all(matches):
        return (sorted({normalized(row[2]) for row in matches})
                if all(row[3].casefold()==abbreviation.casefold() for row in matches) else [])
    return _wrapped_cities(table[:end], abbreviation, len(rows))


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


def amended_names(original, documents, abbreviation):
    """Apply only whole replacements and verify every later associated publication."""
    current = original
    original_changed = False
    for _, label, _, pages in documents:
        text = ' '.join(normalized(page) for page in pages)
        if 'anulacao' in label or 'revogacao' in label:
            explicitly_preserved = _DRAW_ONLY.search(text) and _PRESERVED_ORIGINAL.search(text)
            current = original if explicitly_preserved and not original_changed else []
        elif city := replacement_city(text, abbreviation):
            current = [city]
            original_changed |= current != original
        elif _REPLACE.search(text[:25000]):
            current = original_cities(pages, abbreviation, replacement=True)
            original_changed |= current != original
        elif 'quadro geral de vagas consolidado' in label:
            current = consolidated_cities(pages, abbreviation)
            original_changed |= bool(current and current != original)
        elif not preserves_location(text):
            current = []
            original_changed |= bool(_LOCATION_ACTION.search(text) or _LOCATION_SUBJECT.search(text)
                                     or _REPLACE.search(text))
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
