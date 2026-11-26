"""Distinguish a concurso number from its separately numbered municipal opening act."""

import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.catalog.edition_full_allocation import _UF_CODES
from rebuild.catalog.edition_opening_policy import _ACT


_CONTEST = re.compile(r'\bconcurso publico n[.º°o]*\s*(\d{1,5})/(20\d{2})\b')
_STATUTORY = re.compile(r'\bfaz saber, por este edital, a realizacao e o regramento do '
                       + _CONTEST.pattern + r', para os cargos publicos [^.;]{0,220}'
                       r'cujo provimento sera regido pelo regime estatutario\b')
_FIXED_TERM = re.compile(r'\b(?:a contratacao sera (?:realizada |efetuada )?por (?:prazo|tempo) determinado'
                        r'|pelo periodo de afastamento d[ao] servidor[ao]? substituid[ao])\b')


def statutory_identity(head, heading, text, city, uf, published, *, executive):
    """Return the printed compound identity and signing date for this declaration, when present."""
    declaration = _STATUTORY.search(head, heading.end())
    if not declaration:
        return None
    prior, role = head[:heading.start()], head[heading.end():declaration.start()]
    unit = next((sigla for sigla, code in _UF_CODES.items() if code == uf), None)
    if not unit:
        raise ValueError('Unknown federative unit on the original act')
    jurisdiction = re.escape(city) + '/' + unit
    if (not executive or _ACT.search(head[:declaration.start()]) or _CONTEST.findall(prior) != [declaration.groups()]
            or not re.search(r'\bmunicipio d[aeo] ' + jurisdiction + r'\b',prior)
            or not re.match(r'\s*[-–—:]\s*edital de abertura das inscricoes '
                            r'o representante legal do poder executivo d[aeo] ' + jurisdiction + r',',role)
            or not int(declaration[1]) or declaration[2] != heading[2]):
        raise ValueError('Statutory declaration differs from the printed contest or verified issuing authority')
    stamps = set()
    before_annexes = True
    for page in text.split('\f'):
        lines = [normalized(line) for line in page.splitlines() if line.strip()]
        if _FIXED_TERM.search(' '.join(lines)):
            raise ValueError('Opening contains conflicting fixed-term hiring provisions')
        # An index may list several annex titles before the signature; an actual
        # annex begins its own page. Example signatures there cannot date the act.
        if any(re.match(r'^anexo (?:[ivxlcdm]+|\d+)\s*[-–—:]',line) for line in lines[:9]):
            before_annexes = False
        if not before_annexes:
            continue
        for index,line in enumerate(lines):
            match = re.fullmatch(jurisdiction + r', em (.+)\.', line)
            if match:
                for offset,following in enumerate(lines[index+1:index+9]):
                    if (following == 'prefeito municipal.' or following == 'prefeita municipal.') and offset:
                        name = lines[index+offset]
                        if re.fullmatch(r'[a-z]+(?: [a-z]+){1,9},?',name):
                            stamps.update(dates(match[1]))
    if len(stamps) != 1 or (stamp := stamps.pop()) > published.isoformat() or stamp[:4] != heading[2]:
        raise ValueError('One printed municipal signing date from the original act is required')
    return f'{int(heading[1])}/{heading[2]} (Concurso Público {int(declaration[1])}/{declaration[2]})', stamp
