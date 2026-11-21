"""Qualify signed vacancy-table operations published alongside numbered amendments."""

import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_unimontes_active import _department, _pdf


_OPERATIONS = {
    'ato complementar': ('consolidated', 'Ato complementar do quadro de vagas',
                          r'resultado do sorteio publico e divulgacao do quadro geral de vagas consolidado'),
    'ato administrativo de anulacao de sorteio de vagas': (
        'annulment', 'Anulação do sorteio de vagas', r'ato administrativo de anulacao (?:do resultado )?do sorteio'),
}
_INDEX = re.compile(r'^(.*?)\s*[-–—]\s*edital\s+0*(\d+)(?:/(20\d{2}))?\s*[-–—]\s*(.*)$')


def _operation(label, serial, year):
    match = _INDEX.fullmatch(label)
    if (not match or match[1] not in _OPERATIONS or match[2] != serial
            or match[3] not in (None, year)):
        raise SourceFailure('Unrecognized official vacancy-table act')
    operation, title, heading = _OPERATIONS[match[1]]
    if operation == 'consolidated' and 'quadro geral de vagas consolidado apos o sorteio publico' not in match[4]:
        raise SourceFailure('Unrecognized complementary act scope')
    publications = dates(match[4])
    if len(publications) != 1:
        raise SourceFailure('Unverified vacancy-table publication date')
    return operation, title, heading, publications.pop()


def _signed(pages, opening, institution, department, heading, operation):
    serial, year = opening['identity']['identifier'].split('/')
    first = normalized(pages[0][:12000])
    masthead = re.escape(normalized(institution['government_heading']))
    owned = normalized(institution['name'])
    names = {_department(line) for line in pages[0].splitlines()[:22]}
    edition = rf'edital n[º°o.]?\s*0*{serial}/{year}'
    if (not re.match(masthead, first) or owned not in first[:700]
            or not re.search(rf'\b{edition}\b', first[:1000])
            or not re.search(heading, first[:1800])
            or _department(department) not in names):
        raise SourceFailure('Unverified printed vacancy-table act identity')
    text = ' '.join(normalized(page) for page in pages)
    operative = (r'\bdivulga o quadro geral de vagas consolidado\b' if operation == 'consolidated'
                 else r'\b(?:fica anulado|anular) o resultado (?:consolidado )?do sorteio publico\b')
    if not re.search(operative, text):
        raise SourceFailure('Missing operative vacancy-table clause')
    signed = {stamp for match in re.finditer(r'\b[a-z .\'-]+/[a-z]{2},\s*(?:(?:aos|em)\s+)?'
                                            r'(\d{1,2}[ºo]? de [a-z]+ de 20\d{2})\.', text)
              for stamp in dates(match[1].replace('º',''))}
    if len(signed) != 1:
        raise SourceFailure('Unverified vacancy-table act signature date')
    return signed.pop()


def qualify_operation(fetch, member, opening, institution, department, url, label, deadline):
    """Record one linked operation using its printed issuer, edital and operative clause."""
    serial, year = opening['identity']['identifier'].split('/')
    operation, title, heading, published = _operation(label, serial, year)
    pages, checksum = _pdf(fetch, member, url, deadline)
    signed = _signed(pages, opening, institution, department, heading, operation)
    if not opening['published_on'] <= signed <= published:
        raise SourceFailure('Unverified vacancy-table act chronology')
    return {**opening, 'identity':{**opening['identity'], 'kind':'vacancy_table',
                                   'identifier':f'{serial}/{year} - {title}', 'signed_on':signed},
            'references':[opening['identity']], 'lifecycle':None, 'published_on':published,
            'source':{'url':url,'document_digest':checksum,
                      'proof_id':digest(canonical([member.url,digest(member.raw),label,checksum]))},
            'facts':{'vacancy_table_operation':operation}}
