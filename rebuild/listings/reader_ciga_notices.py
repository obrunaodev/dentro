"""Qualify official municipal opening declarations and numbered, parent-referencing notices."""
from dataclasses import dataclass, replace
from datetime import date
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.catalog.edition_full_allocation import _UF_CODES
from rebuild.institutions.source import canonical, digest
from rebuild.listings.reader_ciga_finality import finality_candidate
from rebuild.listings.reader_ciga_lifecycle import confirmed_suspension
from rebuild.listings.reader_municipal_opening import _DATE, _TEMPORARY, _is_operative_subject, _municipal_issuer
from rebuild.listings.reader_numbered_correction import NumberedCorrection

_NUMBER = r'(?:n[.o°º]*\s*)?(\d{1,4})(?:\s*/\s*(20\d{2}))?'
_REF = re.compile(r'\b(?:concurso publico\s*(?:[-–—]\s*(?:edital\s*)?|(?:de )?que trata o edital\s*|convocado por meio do edital\s*)?'
                  r'|edital (?:de|do) concurso publico\s*)n?[.o°º\s]*(\d{1,4})\s*/\s*(20\d{2})\b')
_RET = re.compile(r'^retificacao\s+' + _NUMBER + r'\s+do edital\b')
_ANNEX = re.compile(r'^anexo\s+(?:[ivxlcdm]+|\d+)\s*[-–—:]')
_ROLES = r'(?:presidente(?: da camara(?: municipal| legislativa| de vereadores)?| do poder legislativo)?|prefeit[oa](?: municipal)?)'


@dataclass(frozen=True)
class MunicipalNotice(NumberedCorrection):
    """A separately published act explicitly referring to one independently approved opening."""

    kind: str
    lifecycle: str | None = None
    assess_finality: bool = False


def _party(scope, issuer):
    level, branch, uf, city = scope.split(':')
    return dict(institution_id='institution:'+digest(canonical(['municipal-direct-authority',level,branch,uf,city])),
                name=issuer,level=level,power=branch,jurisdiction_uf=uf,jurisdiction_city=city)


def _signed(lines, city, uf, day, branch):
    stamp = re.compile(re.escape(city)+r'\s*(?:[-/(]\s*([a-z]{2})\)?)?\s*,\s*(?:em\s+)?('+_DATE+r')\.?$')
    role = re.compile(r'^'+_ROLES+r'(?: (?:do municipio )?d[aeo] '+re.escape(city)+r')?(?:\s*/[a-z]{2})?\.?$')
    confirmed=set()
    for i,line in enumerate(lines):
        if _ANNEX.match(line): break
        match=stamp.fullmatch(line)
        if not match: continue
        if match[1] and _UF_CODES.get(match[1])!=uf: raise ValueError('Conflicting municipal signing UF')
        for j in range(i+2,min(i+17,len(lines))):
            if not role.fullmatch(lines[j]) or _ANNEX.match(lines[j-1]): continue
            if branch=='legislative' and not lines[j].startswith('presidente'): continue
            if branch=='executive' and not lines[j].startswith('prefeit'): continue
            if re.fullmatch(r'[a-z]+(?: [a-z]+){1,10}',lines[j-1]):
                confirmed.update(dates(match[2]));break
    if len(confirmed)!=1 or (signed:=date.fromisoformat(confirmed.pop()))>day:
        raise ValueError('Municipal notice has no unique dated signature by the issuing officer')
    return signed


def _ref(numbers):
    return {f'{int(n)}/{y}' for n,y in numbers}


def inspect(scope, issuer, text, day, source, *, publisher_title=''):
    """Recognize an issuer-signed municipal opening, correction or candidate call from the full act."""
    party=_party(scope,issuer)
    city,authority=_municipal_issuer(issuer,party['power'])
    lines=[normalized(v.replace('№','Nº')).lstrip('� ') for v in text.splitlines() if v.strip()]
    head=' '.join(lines[:40])[:6000]
    if not lines or _TEMPORARY.search(head): return None
    if publisher_title and (order := confirmed_suspension(scope,issuer,text,day,source,publisher_title)):
        return order
    title=next((m for line in lines[:10] if (m:=_RET.match(line))),None)
    refs=_ref(_REF.findall(head))
    if title and len(refs)==1:
        declaration=re.search(r'\btorna publico aos interessados neste concurso publico que, nesta data, '
                              r'fica retificado o edital de concurso publico\b',head)
        if (declaration and _ref(_REF.findall(' '.join(lines))) == refs and
                re.search(r'(?:^|\s)(?:a|o) '+authority.pattern+
                    r',\s*(?:por (?:meio|intermedio) de su[ao] presidente,?\s*(?:sr[ao]?\. [a-z ]+,\s*)?)?$',
                          head[:declaration.start()].rstrip()+' ')):
            signed=_signed(lines,city,party['jurisdiction_uf'],day,party['power'])
            parent=refs.pop()
            return MunicipalNotice(party,parent,f'{int(title[1])}/{signed.year} (Edital {parent})',signed,day,source,'retificacao')
    if publisher_title:
        from rebuild.listings.reader_historic_opening import qualify as opening

        proposal = opening(scope, issuer, text, day, source, publisher_title)
        if proposal is not None:
            return proposal
    candidate = finality_candidate(issuer, text, publisher_title, published=day, uf=party['jurisdiction_uf']) if publisher_title else None
    if publisher_title and len(refs) == 1:
        bulletin = _bulletin(lines, publisher_title, party, city, day, source, refs.pop())
        if bulletin is not None:
            return replace(bulletin, assess_finality=candidate == bulletin.opening)
    if candidate:
        return MunicipalNotice(party, candidate, publisher_title.strip(), day, day, source,
                               'publicacao', assess_finality=True)
    return None


_PHASE = re.compile(r'\b(?:convoc(?:acao|a|ar|ado)|chamamento|homologacao das inscricoes|'
                    r'(?:relacao|mapa) (?:de inscricoes por |de )?candidat[oa]s?[/ ](?:por )?vaga|'
                    r'local e salas? da prova|julgamento dos recursos|resultado (?:final|preliminar|definitivo)|'
                    r'(?:analise|resultado) (?:d[ao]s? )?(?:pedidos|requerimentos)|ensalamento|'
                    r'reclassificacao de candidato|homologa(?:cao d[oae]s?| o) concurso publico|'
                    r'fica(?:m)? (?:nomead[oa]s?|admitid[oa]s?))\b')


def _bulletin(lines, title, party, city, day, source, parent):
    head = ' '.join(lines)[:3600]
    chamber = r'camara(?: municipal| legislativa)?(?: de vereadores)?(?: do municipio)?'
    stem = chamber if party['power'] == 'legislative' else r'(?:prefeitura(?: municipal)?|municipio)'
    employer = re.compile(r'\b'+stem+r' d[aeo] '+re.escape(city)+r'\b')
    # A partner or recipient named inside another issuing authority’s notice
    # cannot establish ownership. Require the local masthead or an issuing clause.
    masthead = re.match(r'^(?:(?:pagina \d+ de \d+|estado de [a-z ]{2,50}?(?= '+stem+r')) )?', head)
    masthead_matches = employer.match(head, masthead.end()) is not None
    officer = r'(?:(?:o|a) presidente da |[oa] )' if party['power']=='legislative' else r'(?:[oa] |prefeit[oa] d[ao] )'
    issuing_clause = re.compile(r'\b'+officer+employer.pattern+
                                r'(?=\s*[,/–—-]| (?:estado de|encaminha|torna publico|no uso)\b)')
    issuing = _is_operative_subject(issuing_clause, head)
    if (not _PHASE.search(head[:1600]) or not (masthead_matches or issuing) or re.search(
            r'\b(?:concurso cultural|licitacao|pregao eletronico|temporari[oa]|selecao simplificada)\b',head)
            or _ref(_REF.findall(' '.join(lines)))!={parent}):
        return None
    if not (re.search(r'\b(?:concurso|edital|inscric|ensalamento|reclassificacao|decreto|portaria|convocacao|'
                      r'ato\b|nomea(?:r|cao))',normalized(title))
            and len(title.strip())<=200):
        return None
    forwarding = re.search(r'\bencaminha,? em anexo,? o edital de convocacao n[.º°o]*\s*(\d{1,4})/(20\d{2}),?'
                           r' referente ao concurso publico',head)
    if forwarding:
        title = f'Comunicação do edital de convocação {int(forwarding[1])}/{forwarding[2]}'
    if re.search(r'\bficam? (?:nomead[oa]s?|admitid[oa]s?)',head) and not re.search(
            r'\b(?:nos termos do edital do concurso publico|em decorrencia de aprovacao em.{0,60}no concurso publico)\b',
            head):
        return None
    # A public posting is dated by its publisher, as in catalog.notice_delivery.
    # It records a notice on the timeline and never infers whole-concurso closure.
    return MunicipalNotice(party,parent,title.strip(),day,day,source,'publicacao')
