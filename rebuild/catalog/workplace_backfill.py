"""Backfill city evidence from retained official opening PDFs via the catalog outbox."""

import argparse
import json
from pathlib import Path
import re
from time import monotonic
from uuid import UUID

from database import connect
from rebuild.blind.handoff_html import normalized
from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.edition_full_allocation import workplace_city_facts
from rebuild.catalog.workplace_amendments import amended_names, linked_documents
from rebuild.catalog.workplace_original import summary_cities, vacancy_rows
from rebuild.events.act_snapshots import _head, _lock
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_content import _pdf_text


_CAMPUS = re.compile(
    r'\b\d+(?:\.\d+)*\.\s*lotacao:\s*as vagas (?:oferecidas|ofertadas) neste edital '
    r'serao lotadas (?:na|no|em) [^.!?;:]{2,240}, no campus (?:de )?(?P<city>[a-z][a-z \x27-]{1,79})\.'
)
_MAX_PDF = 20 * 1024 * 1024
_ANNEX = re.compile(r'^\s*anexo [ivxlcdm]+ [–—-] quadro geral de vagas\s*$')
_CITY_CELL = re.compile(r'([a-z][a-z \x27-]{1,79}?)\s*/\s*([a-z]{2})(?=\s|$)\s*')


def campus_city(pages):
    """Read an exclusive, edital-wide campus assignment rather than a publisher address."""
    text = ' '.join(normalized(page) for page in pages)
    matches = {match['city'].strip() for match in _CAMPUS.finditer(text)}
    city = next(iter(matches)) if len(matches) == 1 else None
    return city if city and ' ou ' not in city else None


def annex_cities(pages, abbreviation):
    """Read a complete vacancy table with an explicit city and UF for every numbered row."""
    lines = [line for page in pages for line in page.splitlines()]
    sections = [i for i, line in enumerate(lines) if _ANNEX.fullmatch(normalized(line))]
    if len(sections) != 1:
        return []
    annex = lines[sections[0]+1:]
    header = next(((i, m) for i, line in enumerate(annex[:60])
                   if (m := re.search(r'(?i)\blocal de\b', line)) and 'códi' in line.casefold()), None)
    if header is None:
        return []
    index, column = header
    left, right = column.start()-2, column.end()+3
    body = annex[index+1:index+301]
    start = next((i for i, line in enumerate(body[:8]) if normalized(line[left:right]) == 'atuacao'), None)
    if start is None:
        return []
    end = next((i for i, line in enumerate(body[start+1:], start+1)
                if re.match(r'^\s*total\s{2,}', line, re.I)), None)
    if end is None:
        return []
    rows = body[start+1:end]
    codes = [int(match[1]) for line in rows if (match := re.match(r'^ {0,4}(\d{2,3}) {2,}\S', line))]
    values = normalized(' '.join(line[left:right].strip() for line in rows))
    cities = []
    while values and (cell := _CITY_CELL.match(values)):
        if cell[2] != abbreviation.casefold() or ' ou ' in cell[1].strip():
            return []
        cities.append(cell[1].strip())
        values = values[cell.end():]
    return sorted(set(cities)) if cities and not values and codes == list(range(1, len(cities)+1)) else []


def _evidence(connection, snapshot, bodies, deadline, contexts=None, *, recheck=False):
    editions = [act for act in snapshot['acts'] if act['identity']['kind'] == 'edital'
                and act['lifecycle'] in ('edital_published', 'registration_open', 'registration_closed')]
    if len(editions) != 1:
        return None, 'opening_unverified'
    opening = editions[0]
    facts, source = opening['facts'], opening['source']
    if facts.get('workplace_cities') and not recheck:
        return None, 'already_verified'
    uf = opening['beneficiary']['jurisdiction_uf']
    if opening['beneficiary']['level'] not in ('state', 'municipal') or not uf:
        return None, 'unsupported_scope'
    if facts.get('workplace_ufs') not in (None, [uf]):
        return None, 'conflicting_uf'
    path = bodies / source['document_digest']
    if not path.is_file() or path.is_symlink() or path.stat().st_size > _MAX_PDF:
        return None, 'original_unavailable'
    raw = path.read_bytes()
    if not raw.startswith(b'%PDF-') or digest(raw) != source['document_digest']:
        return None, 'original_pdf_unverified'
    pages = _pdf_text(raw, deadline)
    city = campus_city(pages)
    names = [city] if city else []
    method = 'explicit-campus'
    abbreviation = connection.execute("""SELECT abbreviation FROM public.dentro_iaia_geography
        WHERE level='uf' AND ibge_code=%s""", (uf,)).fetchone()
    if not abbreviation or not abbreviation[0]:
        return None, 'official_uf_unverified'
    original_rows = vacancy_rows(pages, abbreviation[0])
    if not names:
        names = (sorted({city for city,_ in original_rows.values()}) or annex_cities(pages, abbreviation[0])
                 or summary_cities(pages, abbreviation[0]))
        method = 'vacancy-annex'
    supporting = []
    audit = []
    if facts.get('department_index_url') or facts.get('retification_digest') or facts.get('specialty_table_digest'):
        documents, index_digest = linked_documents(opening, bodies, deadline, contexts=contexts)
        names = amended_names(names, documents, abbreviation[0], audit=audit, original_rows=original_rows)
        if not names and documents and any(term in documents[-1][1] for term in ('anulacao', 'revogacao')):
            return None, 'official_allocation_annulled'
        supporting = [index_digest, *[checksum for _, _, checksum, _ in documents]]
    if not names:
        if facts.get('workplace_cities') and audit and audit[-1]['voided']:
            provenance = digest(canonical(['voided-workplaces', source['document_digest'], supporting]))
            return {**opening, 'facts': {**facts, 'workplace_cities':None},
                    'source': {**source, 'proof_id':provenance}}, None
        if audit:
            return None, 'city_unverified_after:' + audit[-1]['publication']
        return None, 'original_workplace_table_unverified'
    if len(names) > 1 and facts.get('it_status') == 'eligible':
        return None, 'it_role_city_assignment_unverified'
    resolved = workplace_city_facts(connection, {'workplace_names':[{'uf':uf, 'name':name} for name in names]})
    if not resolved:
        return None, 'ibge_city_name_unverified'
    provenance = digest(canonical([method, source['document_digest'], names, resolved, supporting]))
    return {**opening, 'facts': {**facts, 'workplace_ufs':[uf], **resolved,
                                 'workplace_city_evidence':digest(canonical([method, names, supporting[1:]]))},
            'source': {**source, 'proof_id':provenance}}, None


def _apply(connection, snapshot, evidence):
    with connection.transaction():
        contest = snapshot['contest_id']
        for key in sorted({act_key(evidence['identity']), *(act_key(ref) for ref in evidence['references'])}):
            _lock(connection, key)
        _lock(connection, contest)
        if _head(connection, contest) != snapshot:
            return {'status':'superseded'}
        return publish_act(connection, evidence, contest_id=contest)


def main():
    """Audit or publish bounded backfill candidates identified by existing catalog IDs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bodies', type=Path, required=True)
    parser.add_argument('--tls-issuers', type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--recheck', action='store_true')
    parser.add_argument('contests', nargs='+', type=UUID)
    options = parser.parse_args()
    if len(options.contests) > 150:
        parser.error('At most 150 existing catalog contests per run')
    deadline = monotonic() + 240
    with connect('iaia') as connection:
        connection.autocommit = True
        from rebuild.listings.daily import _range_contexts
        contexts = _range_contexts(connection, options.tls_issuers)
        for identifier in dict.fromkeys(options.contests):
            if monotonic() >= deadline:
                raise TimeoutError('City backfill exceeded its total deadline')
            snapshot = _head(connection, identifier)
            result = {'contest_id':str(identifier), 'status':'contest_unverified'}
            if snapshot:
                try:
                    evidence, reason = _evidence(connection, snapshot, options.bodies, deadline, contexts,
                                                 recheck=options.recheck)
                except (ValueError, OSError) as error:
                    evidence, reason = None, str(error)[:160]
                result['status'] = reason or 'verified'
                if evidence:
                    if options.apply:
                        result.update(_apply(connection, snapshot, evidence))
                    result.update(cities=evidence['facts']['workplace_cities'], url=evidence['source']['url'])
            print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
