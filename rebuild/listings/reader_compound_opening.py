"""Verify municipal legislative openings whose published edital number has multiple components."""

from functools import lru_cache
import gzip
import json
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.catalog.edition_full_allocation import _UF_CODES
from rebuild.listings.national_source_leads import INVENTORY
from rebuild.listings.reader_statutory_opening import _FIXED_TERM


_PARTS = r'[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}'
TITLE = re.compile(r'^edital de abertura(?: de inscricoes)?\s+n[.º°o]*\s*(' + _PARTS + r')\s*/\s*(20[0-9]{2})\b')
_OPERATIVE = re.compile(r'\btorna public[oa] a realizacao d[eo] concurso publico\s+'
                        r'(?:veiculado por intermedio|regido nos termos) do edital n[.º°o]*\s*([0-9]{1,5})/(20[0-9]{2})\b')
_PREAMBLE = re.compile(
    r',\s*(?:estado d[aeo] (?P<state>[a-z ]+),\s*)?no uso de suas atribuicoes(?: legais)?,\s*'
    r'(?:mediante as condicoes (?:estipuladas|previstas|estabelecidas) neste edital,\s*)?'
    r'(?:em conformidade com a constituicao federal(?: e com as demais normas infraconstitucionais atinentes a materia)?,\s*)?'
    r'(?:em especial, a lei(?: complementar| municipal)? n[.º°o]*\s*[0-9]+/[0-9]{4}'
    r'(?:\s*[-–—]\s*dispoe sobre [a-z0-9,() -]{1,300}\[\.{3}\])?,\s*)?')
_VACANCIES = re.compile(
    r',\s*sob o regime estatutario,\s*(?:visando (?:a formacao de cadastro de reserva e )?o |para o )'
    r'provimento de vagas do quadro de servidores efetivos do poder legislativo municipal\.(?=\s|$)')


def compound_identifier(number, year):
    """Canonicalize each printed numerical component without losing the edital hierarchy."""
    if not (isinstance(number, str) and re.fullmatch(_PARTS, number)
            and isinstance(year, str) and re.fullmatch(r'20[0-9]{2}', year)):
        raise ValueError('Invalid compound edital number')
    parts = [int(value) for value in number.split('.')]
    if not all(parts):
        raise ValueError('Invalid zero component in edital number')
    return '.'.join(map(str, parts)) + '/' + year


@lru_cache(maxsize=1)
def _states():
    with gzip.open(INVENTORY) as file:
        return {row['ibge_id']: normalized(row['name']) for row in json.load(file)['states']}


def _signature(text, city, uf):
    line_date = re.compile(re.escape(city) + r'\s*(?:\(([a-z]{2})\)|[-/]\s*([a-z]{2})),\s*'
                           r'(\d{1,2} de [a-z]+ de \d{4}|\d{2}/\d{2}/\d{4})\.?')
    stamps = set()
    for page in text.split('\f'):
        lines = [normalized(line) for line in page.splitlines() if line.strip()]
        if any(re.match(r'^anexo (?:[ivxlcdm]+|\d+)\b', line) for line in lines[:4]):
            break
        if _FIXED_TERM.search(' '.join(lines)):
            raise ValueError('Legislative opening contains conflicting fixed-term hiring provisions')
        for line, name, title in zip(lines, lines[1:], lines[2:]):
            mark = line_date.fullmatch(line)
            if not mark or not re.fullmatch(r'[a-z\'-]+(?: [a-z\'-]+){1,9}', name):
                continue
            if not re.fullmatch(r'presidente da camara(?: legislativa| municipal| de vereadores)?', title):
                continue
            if _UF_CODES.get(mark[1] or mark[2]) != uf:
                raise ValueError('Legislative signing location conflicts with verified territory')
            stamps.update(dates(mark[3]))
    if len(stamps) != 1:
        raise ValueError('Legislative opening requires a single dated municipal signature before the annexes')
    return stamps.pop()


def identity(text, head, heading, authority, city, uf, published):
    """Bind a compound legislative act to its issuer, employment regime and dated signature."""
    identifier = compound_identifier(*heading.groups())
    clause = head[heading.end():].lstrip()
    subject = re.match(r'(?:o|a) ', clause)
    issuer = authority.match(clause, subject.end()) if subject else None
    opens = list(_OPERATIVE.finditer(clause[:1200]))
    if not issuer or not clause[issuer.start():].startswith('presidente da camara') or len(opens) != 1:
        raise ValueError('Compound opening requires the verified legislative issuer and an operative declaration')
    declaration, = opens
    preamble = clause[issuer.end():declaration.start()]
    # The verb must belong to this officer. A prefix match also accepts quotations and negations.
    authority_clause = _PREAMBLE.fullmatch(preamble)
    if not authority_clause:
        raise ValueError('Compound opening lacks the issuing officer’s declaration')
    if (state := authority_clause['state']) and state != _states().get(uf):
        raise ValueError('Named legislative jurisdiction disagrees with verified state')
    if (int(declaration[1]) != int(heading[1].split('.')[0]) or declaration[2] != heading[2]
            or not _VACANCIES.match(clause, declaration.end())):
        raise ValueError('Compound opening and operative employer, regime or numbering disagree')
    signed = _signature(text, city, uf)
    if signed > published.isoformat() or signed[:4] != heading[2]:
        raise ValueError('Compound opening signature differs from year or publication date')
    return identifier, signed
