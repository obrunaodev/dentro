"""Recognize numbered corrections whose referenced concurso omits the opening's signing date."""

from dataclasses import dataclass
from datetime import date
import re

from rebuild.blind.handoff_html import normalized, dates
from rebuild.institutions.source import canonical, digest
from rebuild.listings.reader_municipal_opening import _DATE, _TEMPORARY, _municipal_issuer


_PARENT = re.compile(r'\bconcurso\s+p[uú]\u0301?blico\s+(?:n[.º°o]*\s*)?(\d{1,5})/(20\d{2})\b', re.I)
_NUMBER = r'(?:n[.º°o]*\s*)?(\d{1,5})(?:/(20\d{2}))?\b'
_HEADING = re.compile(r'\bedital de retificacao\s+' + _NUMBER)
_DECLARATION = re.compile(r'\btorna public[oa] o edital de retificacao\s+' + _NUMBER + r'\s+do concurso publico\b')
_OPERATIVE = re.compile(
    r'(?:\s+(?:n[.º°o]*\s*)?\d{1,5}/20\d{2})?\s*,\s*'
    r'(?:que\s+|nos termos (?:a seguir|abaixo)\s*:\s*(?:art\.?\s+\d{1,3}[oº°]?\s+)?)'
    r'(?:alteram?|prorrogam?|promovem?\s+(?:as seguintes\s+)?alteracoes|'
    r'ficam?\s+(?:alterad[oa]s?|prorrogad[oa]s?|retificad[oa]s?))\b')
_SUPERSEDING = re.compile(r'\b(?:suspens\w*|suspende\w*|cancel\w*|sem efeito|revog\w*|anula\w*)\b')


def printed_contests(text):
    """Return the explicitly printed concurso numbers independently of edital numbering."""
    if not isinstance(text, str) or len(text) > 16 * 1024 * 1024:
        raise ValueError('Bounded original text required for the printed concurso numbers')
    # Search the complete original. A second reference in an annex still makes the binding ambiguous.
    return {f'{int(n)}/{y}' for n, y in _PARENT.findall(text)}


@dataclass(frozen=True)
class NumberedCorrection:
    beneficiary: dict
    opening: str
    identifier: str
    signed: date
    published: date
    source: dict


def inspect(scope, issuer, text, published, source):
    """Recognize an operative numbered correction and leave all other styles to their existing reader."""
    head = normalized(text[:5000])
    match = _HEADING.search(head[:450])
    if not match:
        return None
    if (_TEMPORARY.search(head) or re.search(
            r'\b(?:onde se le|retificacao (?:da|de) publicacao|sem efeito|anula\w*|revoga\w*)\b', head)):
        raise ValueError('Only a direct operative edital correction can use a numbered reference')
    calls = list(_DECLARATION.finditer(head))
    parents = printed_contests(text)
    own = {int(n) for n, _ in _HEADING.findall(head)}
    if len(calls) != 1 or len(parents) != 1 or len(own) != 1 or not int(match[1]):
        raise ValueError('Correction lacks unique printed correction and concurso numbers')
    if _SUPERSEDING.search(head[:calls[0].start()]):
        raise ValueError('A superseding notice requires its own qualification')
    if _OPERATIVE.match(head, calls[0].end()) is None:
        raise ValueError('Correction has no affirmative change in its operative declaration')
    level, power, uf, code = scope.split(':')
    city, who = _municipal_issuer(issuer, power)
    prefix = head[:calls[0].start()]
    # Accept the publishing authority as the grammatical subject, followed only by representation clauses.
    subjects = [m for m in who.finditer(prefix) if not re.search(r'\b(?:para|com|pela|da|de)\s+(?:a\s+)?$',prefix[:m.start()])
                and re.fullmatch(r'(?:/\s*[a-z]{2})?\s*,?\s*(?:por (?:meio|intermedio) (?:d[eo] |de seu |do seu )?'
                                 r'(?:seu )?presidente\s*,?\s*)?(?:no uso de suas atribuicoes legais\s*,?\s*)?',
                                 prefix[m.end():])]
    if not subjects:
        raise ValueError('Correction issuer does not own its operative declaration')
    footer = normalized(text[-1400:])
    signature = re.findall(r'\b' + re.escape(city) + r'\s*,?\s*(?:(?:/\s*|\(\s*|-\s*)([a-z]{2})\s*\)?)?\s*,\s*(' + _DATE + r')\b',footer)
    from rebuild.catalog.edition_full_allocation import _UF_CODES
    stamps = {s for state,raw in signature if not state or _UF_CODES.get(state) == uf for s in dates(raw)}
    if len(stamps) != 1 or any(state and _UF_CODES.get(state) != uf for state,_ in signature):
        raise ValueError('Correction has no unique municipal signing date')
    signed = date.fromisoformat(stamps.pop())
    if signed > published or any(y and int(y) != signed.year for _,y in _HEADING.findall(head)):
        raise ValueError('Correction numbering conflicts with signing or publication date')
    institution = 'institution:' + digest(canonical(['municipal-direct-authority',level,power,uf,code]))
    party = dict(institution_id=institution,name=issuer,level=level,power=power,jurisdiction_uf=uf,jurisdiction_city=code)
    return NumberedCorrection(party,parents.pop(),f'{int(match[1])}/{signed.year}',signed,published,source)
