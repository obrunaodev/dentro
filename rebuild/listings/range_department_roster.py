"""Resolve current department-directory membership independently from registration dates."""
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import canonical, digest
from rebuild.listings.faculty_opening_areas import opening_areas, opening_status
from rebuild.listings.faculty_specialties import _POSITIVE, closed_specialties
from rebuild.listings.range_archive import read_archive_html
from rebuild.listings.range_court_dspace import _link, _nodes_for, _text
from rebuild.listings.range_http import MIB, SourceFailure

_OPENING = re.compile(r'^edital\s+(?:n[º°o.]?\s*)?0*([1-9]\d{0,3})(?:/(20\d\d))?\s*[-–]\s*(.+?)\s*[-–]\s*publicad[oa] em (.+)$')
_EDITION = re.compile(r'\bedital\s+(?:n[º°o.]?\s*)?0*([1-9]\d{0,3})(?:/(20\d\d))?\b')
_CLOSURE = re.compile(r'\b(?:homolog\w*|cancel\w*|suspens\w*|revog\w*|anul\w*)\b')
_INTERMEDIATE = re.compile(r'\b(?:anulacao de sorteio de vagas|homologacao d[ao]s? (?:inscric\w*|isenc\w*))\b')
_PROCEDURE = re.compile(r'\b(?:data de realizacao|periodo de (?:inscric\w+|pedido de isencao)|reserva de vagas|'
                        r'da apuracao da nota final|do resultado da prova|nomeacao, posse e exercicio|'
                        r'distribuicao das reservas|titulos: quadro de pontuacoes|atendimento especial|exemplo ilustrativo)\b')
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
    title = re.compile(rf'^\s*edital\s+n[º°o.]?\s*0*{serial}/{year}\s*[-–]\s*\d+[ªa]\s+retificacao$')
    header = []
    for line in pages[0].splitlines()[:18]:
        if normalized(line):
            header.append(normalized(line))
        if title.fullmatch(normalized(line)):
            break
    else:
        header = []
    body = [pages[0]]
    for page in pages[1:]:
        lines = page.splitlines()
        starts = [(i, normalized(line)) for i, line in enumerate(lines[:22]) if line.strip()]
        # Only an exact repeated running title can be removed between ONDE SE LÊ / LEIA-SE.
        if header and [line for _, line in starts[:len(header)]] == header:
            lines = lines[starts[len(header)-1][0]+1:]
        body.append('\n'.join(lines))
    clauses = re.split(r'(?m)^\s*[IVXL]+\s*[–-]\s*', '\n'.join(body))[1:]
    if not clauses:
        return False
    for clause in clauses:
        heading = normalized(clause[:1100]).split('onde se le')[0]
        if len(clause) > 99000:
            return False
        full = normalized(clause)
        before, separator, after = full.partition('leia-se')
        if _MATERIAL.search(full) or (separator and 'onde se le' in before
                                      and _POSITIVE.search(before.split('onde se le')[-1]) and not _POSITIVE.search(after)):
            return False
        if re.match(r'(?:permanecem inalterad|ficam mantidas as demais disposicoes|fica assegurado.{0,90}isencao|'
                    r'em razao da inclusao da metodologia de equidade|para fins de aplicacao do prazo de impugnacao)', heading):
            continue
        if re.match(r'(?:no item|nos itens|no subitem|no anexo (?:ii[i-v]?|iv|v[i]?)\b|fica acrescentado o anexo [a-z]\b)', heading):
            if _PROCEDURE.search(heading):
                continue
        if re.match(r'no anexo i\b', heading):
            if 'perfis complementares' in heading and 'de carater descritivo' in heading:
                continue
            codes = re.search(r'(?:do|dos) codigos?\s+([\d, e]+)\b', heading)
            if codes and re.search(r'formacao academica e habilitacao minima', heading):
                if not {int(c) for c in re.findall(r'\d+', codes[1])} & positive_codes:
                    continue
        if 'tornado sem efeito' in heading and 'perfis complementares' in normalized(clause):
            continue
        return False
    return True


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


def prove_member(fetch, roster, department, member_url, institution, as_of, deadline, skip=()):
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
    try:
        facts['it_status'], rows, supporting = _current_areas(fetch, member, related, pages, serial, year, deadline)
    except (ValueError, OSError, TimeoutError):
        # An unavailable specialty annex cannot invalidate a separately proven original.
        rows, supporting = [], []
        facts['specialty_qualification'] = 'attachment_unverified'
    if facts['it_status'] != 'unresolved':
        facts['specialty_table'] = rows
    elif 'specialty_qualification' not in facts:
        facts['specialty_qualification'] = 'current_vacancy_table_unconfirmed'
    issuer = institution['institution_id']
    act = {'identity': {'issuer_id': issuer, 'kind': 'edital', 'identifier': f'{serial}/{year}', 'signed_on': signed},
           'references': [], 'beneficiary': {'institution_id': issuer, 'name': institution['name'], 'level': 'state',
           'power': 'executive', 'jurisdiction_uf': institution['jurisdiction_uf'], 'jurisdiction_city': None},
           'lifecycle': 'edital_published', 'published_on': published,
           'source': {'url': url, 'document_digest': checksum, 'proof_id': digest(canonical(
               [url, checksum, member.url, digest(member.raw), facts, supporting]))}, 'facts': facts}
    validate_evidence(act)
    return act
