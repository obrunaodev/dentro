"""Qualify operative municipal corrections that identify a compound opening edital."""

from dataclasses import dataclass
from datetime import date
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.catalog.edition_full_allocation import _UF_CODES
from rebuild.institutions.source import canonical, digest
from rebuild.listings.reader_municipal_opening import _DATE, _municipal_issuer, _TEMPORARY
from rebuild.listings.reader_numbered_correction import NumberedCorrection, _SUPERSEDING
from rebuild.listings.scope_policy import applicable


_TITLE = re.compile(r'^\s*(?:edital de\s+)?' + r'\s*'.join('retificacao') +
                    r'\s+n\s*[.º°o\s]*(\d(?:\s*\d){0,4})(?:\s*/\s*(20\d{2}))?(?=\s*[-–—:.,]|$)')
_ED = re.compile(r'\bedital(?: de abertura)?\s+n[.º°o\s]*(\d{1,5}(?:\.\d{1,5}){0,3})\s*/\s*(20\d{2})(?![\d./])')
_OPERATIVE = re.compile(r'\bart\.?\s*1[º°o]?\s*[.:-]?\s*(?:fica retificado|retifica-se) o edital de abertura do concurso publico\b')
_AUTHORITY = {'executive': r'prefeit[oa](?: municipal)?', 'legislative': r'presidente da camara(?: (?:municipal|legislativa))?'}


@dataclass(frozen=True)
class CompoundCorrection(NumberedCorrection):
    """An opening-edital citation, optionally with its own explicitly printed date."""

    parent_signed: str | None


def _signing(text, city, branch, uf):
    lines = [normalized(line) for line in text.split('\f')[-1].splitlines() if line.strip()]
    stamp = re.compile(re.escape(city) + r'\s*(?:\(\s*([a-z]{2})\s*\)|/\s*([a-z]{2}))?,\s*(' + _DATE + r')\.?$')
    signatory = re.compile(_AUTHORITY[branch] + r'(?:(?: do municipio)? d[aeo] ' + re.escape(city) + r')?\.?$')
    witnessed = set()
    for i, line in enumerate(lines):
        match = stamp.fullmatch(line)
        if not match:
            continue
        if (match[1] or match[2]) and _UF_CODES.get(match[1] or match[2]) != uf:
            raise ValueError('Correction signing jurisdiction conflicts with its publisher')
        block = lines[i+1:i+13]
        if any(signatory.fullmatch(role) and re.fullmatch(r'[a-z]+(?: [a-z]+){1,9}', block[pos-1])
               for pos, role in enumerate(block) if pos):
            witnessed.update(dates(match[3]))
    if len(witnessed) != 1:
        raise ValueError('Correction has no unique date signed by its issuing authority')
    return date.fromisoformat(witnessed.pop())


def _official_declaration(head, first, authority, uf):
    from rebuild.listings.reader_compound_opening import _states

    declaration = head.removeprefix(first).lstrip().partition('torna publico o que segue')
    subject = re.match(r'(?:o |a )?(' + authority.pattern + r')', declaration[0])
    article = _OPERATIVE.match(declaration[2].lstrip('.:; '))
    if (not declaration[1] or not subject or not re.match(r'(?:presidente da camara|prefeit[oa])\b',subject[1])
            or not article or _TEMPORARY.search(head) or _SUPERSEDING.search(first)):
        raise ValueError('Compound correction lacks the issuing authority and an affirmative opening amendment')
    preamble = declaration[0][subject.end():]
    state = re.match(r'^,\s*estado d[aeo] ([a-z ]+),', preamble)
    if (not _ED.search(preamble) or state and state[1] != _states().get(uf) or not re.match(
            r'^,\s*(?:estado d[aeo] [a-z ]+,\s*)?no uso de suas atribuicoes\b', preamble)):
        raise ValueError('Correction declaration does not match the enrolled municipality and state')
def _parent_reference(doc):
    from rebuild.listings.reader_compound_opening import compound_identifier

    refs = list(_ED.finditer(doc))
    numbers = {compound_identifier(m[1],m[2]) for m in refs if '.' in m[1]}
    if len(numbers) != 1 or any('.' not in m[1] for m in refs):
        raise ValueError('Correction lacks a unique printed opening edital reference')
    explicit = {stamp for m in refs if (p:=re.match(r'\s*,?\s*(?:de\s+)?('+_DATE+r')\b',doc[m.end():]))
                for stamp in dates(p[1])}
    if len(explicit)>1:
        raise ValueError('Correction has conflicting printed dates')
    return numbers.pop(), next(iter(explicit),None)


def inspect(scope, issuer, text, published, source):
    """Return a compound correction only after its authority, opening reference and operative change agree."""
    if (not applicable(scope) or not scope.startswith('municipal:') or not isinstance(issuer,str)
            or not isinstance(source,dict) or not isinstance(text,str)
            or not 0 < len(text) <= 16*1024*1024 or type(published) is not date):
        raise ValueError('A scoped municipal correction with a dated publication is required')
    first = next((normalized(line) for line in text[:1200].splitlines() if line.strip()), '')
    title = _TITLE.match(first)
    if not title:
        return None
    head = normalized(text[:6000])
    if not any('.' in ref[1] for ref in _ED.finditer(head)):
        return None
    level, branch, uf, code = scope.split(':')
    city, authority = _municipal_issuer(issuer, branch)
    _official_declaration(head, first, authority, uf)
    parent, parent_signed = _parent_reference(normalized(text))
    signed = _signing(text, city, branch, uf)
    titles = [m for line in text.splitlines() if (m := _TITLE.match(normalized(line)))]
    numbers = {int(''.join(m[1].split())) for m in titles}
    if len(numbers) != 1 or 0 in numbers or signed>published or any(m[2] and int(m[2])!=signed.year for m in titles):
        raise ValueError('Correction has conflicting printed numbers or dates')
    correction_number = numbers.pop()
    party = dict(institution_id='institution:'+digest(canonical(['municipal-direct-authority',level,branch,uf,code])),
                 name=issuer,level=level,power=branch,jurisdiction_uf=uf,jurisdiction_city=code)
    return CompoundCorrection(party,parent,f'{correction_number}/{signed.year} (Edital {parent})',signed,published,source,
                              parent_signed)
