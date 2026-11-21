"""Qualify separately signed amendments from the university's official department rows."""
from collections import Counter
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_http import SourceFailure


_DATE = r'\d{1,2} de [a-z]+ de 20\d{2}'
_ROW = re.compile(r'([1-9]\d{0,2})[ªa] retificacao\s*[-–]\s*edital\s+'
                  rf'(?:n[º°o.]?\s*)?0*([1-9]\d{{0,3}})(?:/(20\d{{2}}))?\s*[-–]\s*publicad[oa] em ({_DATE})')


def _signing_date(pages, institution, department, serial, year, number, version):
    government, name, alias = (re.escape(normalized(institution[key]))
                               for key in ('government_heading', 'name', 'heading_alias'))
    pages_text = [normalized(page) for page in pages]
    first = pages_text[0][:8000]
    edition = rf'edital n[º°o.]?\s*0*{serial}/{year}'
    title = re.compile(rf'{edition}\s*[-–]\s*{number}[ªa] retificacao')
    headings = [normalized(line) for line in pages[0].splitlines()[:22]]
    masthead = rf'edital de concurso publico da {name} [-–] {alias}'
    if version == 2:
        faculty = (rf'{name} [-–] {alias} concurso publico de provas e titulos para '
                   r'(?:(?:provimento de cargos (?:da|na) carreira de )?professor de educacao superior)')
        masthead = rf'(?:{masthead}|{faculty})'
    # The numbered masthead and official index carry the ordinal when the declaration omits it.
    ordinal = rf'(?:{number}[ªa] )?' if version == 2 or number == '1' else rf'{number}[ªa] '
    declaration = rf'a {ordinal}retificacao do {edition}'
    if version == 2:
        contest = rf'a {number}[ªa] retificacao do concurso publico de provas e titulos .{{1,240}}{re.escape(department)}'
        declaration = rf'(?:{declaration}|{contest})'
    if (not re.match(rf'{government} {masthead}\b', first)
            or not any(title.fullmatch(line) for line in headings)
            or not re.search(rf'\b{re.escape(department)} {title.pattern}\b', first)
            or not re.search(rf'\btorna publica {declaration}\b', first)):
        raise SourceFailure('ongoing_department_amendment_identity_unverified')
    signature = re.compile(rf'\breitoria da {name} [-–] {alias}, em [a-z .\'-]+/[a-z]{{2}}, (?:aos|em) ({_DATE})\.')
    signed = {stamp for page in pages_text for match in signature.finditer(page) for stamp in dates(match[1])}
    if len(signed) != 1:
        raise SourceFailure('ongoing_department_amendment_signature_unverified')
    return signed.pop()


def _amendment(fetch, opening, institution, deadline, url, label, published, number, version):
    from rebuild.listings.range_unimontes_active import _pdf

    parent = opening.act
    serial, year = parent['identity']['identifier'].split('/')
    pages, checksum = _pdf(fetch, opening.member, url, deadline)
    signed = _signing_date(pages, institution, opening.full_department, serial, year, number, version)
    if not parent['published_on'] <= signed <= published:
        raise SourceFailure('ongoing_department_amendment_chronology_unverified')
    original = parent['source']
    proof = digest(canonical([opening.member.url, digest(opening.member.raw), label, url, checksum,
                              parent['identity'], original['url'], original['document_digest']]))
    act = {'identity': {**parent['identity'], 'kind': 'retificacao',
                        'identifier': f'{serial}/{year} - {number}ª retificação', 'signed_on': signed},
           'references': [parent['identity']], 'beneficiary': parent['beneficiary'],
           'lifecycle': None, 'published_on': published,
           'source': {'url': url, 'document_digest': checksum, 'proof_id': proof},
           'facts': {'department_index_url': opening.member.url}}
    validate_evidence(act)
    return act


def read_amendments(result, fetch, opening, institution, window, day, deadline, *, version, target=None):
    """Append in-window amendments whose row, original PDF and signed parent agree."""
    start, end = (value.isoformat() for value in window)
    end = min(end, day.isoformat())
    serial, year = opening.act['identity']['identifier'].split('/')
    rows = []
    for url, label in opening.related:
        row = _ROW.fullmatch(label)
        if row is None or row[2] != serial or row[3] not in (None, year):
            continue
        published = dates(row[4])
        if len(published) == 1:
            rows.append((url, label, published.pop(), row[1]))
    counts = Counter(number for _, _, _, number in rows)
    for url, label, published, number in rows:
        if not start <= published <= end or target not in (None, url):
            continue
        try:
            if counts[number] != 1:
                raise SourceFailure('ongoing_department_amendment_row_ambiguous')
            result['official_acts'].append(_amendment(fetch, opening, institution, deadline, url, label, published, number, version))
        except (ValueError, OSError, TimeoutError) as error:
            result['gaps'].append({'url': url, 'reason': str(error)[:240]})
