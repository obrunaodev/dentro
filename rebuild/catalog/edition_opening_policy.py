"""Validate a bounded review against the original publisher-owned edital text."""

from datetime import date
import re

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest


_NUMBER = re.compile(r'^edital(?: de concurso publico)?(?: [a-z][a-z0-9-]{1,15}(?:/[a-z][a-z0-9-]{1,15}){0,2})?'
                     r'\s+(?:n\s*[.º°oᵒ]*\s*)?([0-9]{1,4})(?:\s*/\s*([0-9]{4}))?\b')
_ACT = re.compile(r'\b(?:retific\w*|homolog\w*|suspens\w*|reabert\w*|prorrog\w*|revog\w*|convoca\w*|resultados?|classificacao)\b')
_OPEN = re.compile(r'\b(?:torna[m]? public[ao] (?:a abertura das inscricoes|a realizacao|que estarao abertas as inscricoes|'
                   r'o edital que rege|a abertura)|informa[m]? que realizara[m]?|abertura das inscricoes)\b')
_OPEN_TITLE = re.compile(r'^concurso publico(?: de provas(?: e titulos)?)? para o provimento de cargos\b')
_ROLE = re.compile(r'\b(?:cargo|cargos|emprego|empregos|funcao|codigo|especialidade|area|vaga|vagas)\b')
_CAREER_VACANCIES = re.compile(r'\bvagas do cargo da carreira de ([A-ZÀ-Ü][A-ZÀ-Üa-zà-ü ]{5,95}) '
                               r'\([A-Z0-9]{2,16}\), n[ií]vel\b', re.I)
_MONTHS = ('janeiro','fevereiro','marco','abril','maio','junho','julho','agosto','setembro','outubro','novembro','dezembro')
_REVIEW = {'reviewer','reason','issuer_id','issuer_scope','issuer','opening','declaration','signature','offering','designation'}


def _text(value, maximum):
    return type(value) is str and 0<len(value)<=maximum and value.isprintable() and value==value.strip()


def _cite(value):
    if (type(value) is not dict or set(value)!={'page','literal'} or type(value['page']) is not int
            or not 1<=value['page']<=2000 or not _text(value['literal'],500)):
        raise ValueError('Exact physical page and bounded printed literal required')
    return value


def _signed(literal):
    found = re.findall(r'\b([0-9]{1,2}) de ('+'|'.join(_MONTHS)+r') de ([0-9]{4})\b',normalized(literal))
    if len(found)!=1:
        raise ValueError('One exact printed signature or heading date required')
    number,month,year = found[0]
    return date(int(year),_MONTHS.index(month)+1,int(number))


def _opening(review,published):
    heading = normalized(review['opening']['literal'])
    match = _NUMBER.match(heading)
    signed = _signed(review['signature']['literal']) if review['signature'] is not None else None
    declaration = normalized(review['declaration']['literal'])
    year = (int(match[2]) if match and match[2] else signed.year if signed else None)
    titled = review['declaration']['page']==review['opening']['page'] and _OPEN_TITLE.match(declaration)
    if (match is None or int(match[1])==0 or year is None or not 1900<=year<=published.year
            or (signed is not None and (signed>published or signed.year!=year))
            or _ACT.search(heading) or 'processo seletivo simplificado' in declaration
            or 'concurso publico' not in declaration or (not _OPEN.search(declaration) and not titled)
            or _ACT.search(declaration) or review['declaration']['page']<review['opening']['page']):
        raise ValueError('Printed identifier, signature and declaration do not establish an original concurso opening')
    return int(match[1]),year,signed


def _label_key(text):
    return ' '.join(re.findall(r'[^\W_]+',normalized(text)))


def _agency_key(text):
    suffix = r'(?: \([A-Z][A-Z0-9-]{1,15}\)| [-–—] [A-Z][A-Za-z0-9-]{1,24})$'
    label = _label_key(re.sub(suffix,'',text))
    return re.sub(r'\bdo municipio de\b','de',re.sub(r'\bs a$','',label)).strip()


def _designation(designation,literal):
    if type(designation) is not dict or set(designation)!={'code','title','area','specialty'}:
        raise ValueError('Exact printed role designation required')
    code = designation['code']
    if code is not None and (type(code) is not int or not 1<=code<=9999 or not re.search(
            rf'^(?:0*{code}\s+|(?:codigo|cargo|emprego)\s+0*{code}(?:\s|:|-))',normalized(literal))):
        raise ValueError('Offering code lacks the selected printed evidence')
    tokens = ' '+_label_key(literal)+' '
    for label in ('title','area','specialty'):
        value = designation[label]
        if value is None and label!='title':
            continue
        if (not _text(value,96) or not _label_key(value) or (' '+_label_key(value)+' ') not in tokens
                or _label_key(value).split()[-1] in ('a','ao','e','da','de','do','em','na','no','ou','para')):
            raise ValueError('Role designation is absent from the selected printed evidence')
    # A supplied title must delimit a complete visible label, never a prefix of a longer designation.
    parts = re.split(r'\s*[:/–—|,]+\s*|\s+-\s+|\s+(?:\d+\s+horas|n[ií]vel|curso de)\b',literal,flags=re.I)
    def role_part(text):
        return _label_key(re.sub(r'^(?:[0-9]+[.)]?\s+|(?:cargos?|empregos?|codigo|especialidade|area)\s+)+',
                                 '',normalized(text)))
    qualified = [role_part(part) for part in parts]
    if career := _CAREER_VACANCIES.search(literal):
        qualified.append(_label_key(career[1]))
    if (_label_key(designation['title']) not in qualified or not _label_key(designation['title'])
            or (code is None and not _ROLE.search(tokens)
                and not re.search(r'\b(?:analista|tecnico|assistente|auditor|engenheiro|especialista|desenvolvedor)\b',
                                  _label_key(designation['title'])))):
        raise ValueError('Selected text does not establish a complete opening role')
    if any(value is not None and _label_key(value) not in qualified
           for value in (designation['area'],designation['specialty'])):
        raise ValueError('Area or specialty is only part of the printed designation')
    return designation


def _ordered(opening, role):
    return opening['page']<role['page'] or (opening['page']==role['page'] and opening['stop']<=role['start'])


def validate(review, candidate, manifest, issuer_name, prove):
    """Derive only the signed opening and role explicitly supported by the approved full source."""
    if (type(review) is not dict or set(review)!=_REVIEW or not _text(review['reviewer'],150)
            or not _text(review['reason'],500) or not isinstance(review['issuer_id'],str)
            or not re.fullmatch(r'institution:[0-9a-f]{64}',review['issuer_id'])
            or (review['issuer_scope'] is not None and not _text(review['issuer_scope'],80))):
        raise ValueError('Bounded exact-edital review and registered issuer required')
    required = ('issuer','opening','declaration','offering')
    citations = {key:_cite(review[key]) for key in required}
    if review['signature'] is not None:
        citations['signature'] = _cite(review['signature'])
    issuer = _agency_key(citations['issuer']['literal'])
    source_issuer = manifest['capture']['agency'] if candidate['source']!='dou' else candidate['agency']
    hierarchy = {_agency_key(label) for label in source_issuer.split('/' if candidate['source']=='dou' else '\n')}
    if not issuer or issuer!=_agency_key(issuer_name) or issuer not in hierarchy:
        raise ValueError('Official publication and retained declaration do not bind the registered issuer')
    number,year,signed = _opening(review,date.fromisoformat(candidate['date']))
    role = _designation(review['designation'],citations['offering']['literal'])
    proofs = {key:prove(value['literal'],value['page'],role=key=='offering') for key,value in citations.items()}
    if (not _ordered(proofs['opening'],proofs['offering']) or not _ordered(proofs['opening'],proofs['declaration'])
            or proofs['opening']['page']!=manifest['opening_page']):
        raise ValueError('Opening and offering are not ordered within the approved original edital')
    return {'number':number,'edition_year':year,'signed_on':signed.isoformat() if signed else None,'role':role,'proofs':proofs,
            'review_digest':digest(canonical([2,candidate,manifest,review,proofs]))}
