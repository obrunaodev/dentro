"""Recognize an archived municipal opening from its operative act and dated issuer signature."""
from datetime import date
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.catalog.edition_full_allocation import _UF_CODES
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.listings.reader_ciga_notices import _party
from rebuild.listings.reader_municipal_opening import _DATE, _municipal_issuer
from rebuild.listings.scope_policy import applicable

_NUMBER = re.compile(r'(?<![\d./])0*(\d{1,5})\s*/\s*(20\d{2})(?![\d/])')
_TITLE = re.compile(r'^(?:extrato (?:do|de) )?(?:edital\b|concurso publico\b)')
_FOLLOWUP = re.compile(r'\b(?:retific\w*|altera\w*|convoc\w*|homolog\w*|resultado\w*|anexos?|'
                       r'gabaritos?|ensalamento|prorrog\w*|suspens\w*|nomea\w*|cancel\w*|republica\w*)\b')
_TEMP = re.compile(r'\b(?:processo seletivo simplificado|(?:contratacao|admissao|designacao|contrato de trabalho) '
                   r'(?:em carater temporario|por (?:prazo|tempo) determinado|temporaria)|'
                   r'(?:cargos?|vagas?|funcoes|funcao) (?:de carater )?temporari[ao]s?)\b')
_PERMANENT = re.compile(r'\b(?:cargos? (?:de (?:carater|provimento) )?efetivos?|quadro permanente|'
                        r'(?:vagas?|pessoal) (?:em |de )?carater efetivo|regime (?:juridico )?(?:estatutario|celetista))\b')
_CAREER_STAFF = re.compile(r'preenchimento (?:de categorias? funciona(?:l|is)\b.{0,115}\bquadros? de pessoal|'
                           r'de vagas no quadro de cargos publicos)')
_APPOINT = re.compile(r'\b(?:no ato da nomeacao sera desclassificado|convocacao para nomeacao obedecera '
                      r'(?:rigorosamente )?a ordem de classificacao)\b')
_NAME = r"[a-z][a-z'’-]*(?: [a-z][a-z'’-]*){1,10}"


def _identity(title, head):
    if not _TITLE.match(title) or 'concurso publico' not in title or _FOLLOWUP.search(title):
        return None
    offered = {(int(n), year) for n, year in _NUMBER.findall(title)}
    if len(offered) != 1:
        return None
    number, year = offered.pop()
    printed = re.findall(r'\b(?:edital(?: (?:d[oe] )?concurso publico)?|concurso publico)\s*'
                         r'(?:[-–—]\s*edital\s*)?(?:n[.º°o]*\s*)?(\d{1,5})\s*/\s*(20\d{2})\b', head[:1300])
    if not number or any((int(n), y) != (number, year) for n, y in printed):
        return None
    if not printed and not re.fullmatch(r'edital (?:de|do) concurso publico n[.º°o]*\s*\d{1,5}\s*/\s*20\d{2}', title):
        return None
    return f'{number}/{year}'


def _opens(head, lines, issuer, city, branch):
    verb = re.search(r'\btorna[m]? public[ao]\b', head[:1800])
    if not verb:
        return False
    before, after = head[:verb.start()], head[verb.end():verb.end()+1000]
    if _FOLLOWUP.search(before[:210]):
        return False
    # In a joint municipal header the opening clause must name which power is hiring.
    actors = list(issuer.finditer(before[-760:]))
    represented = branch == 'legislative' and re.search(r'\bmunicipio d[aeo] ' + re.escape(city) +
            r'(?:\s*[-/][a-z]{2})?, por meio da camara municipal,?\s*$', before)
    if not actors and not represented:
        return False
    if actors:
        tail = before[-760:][actors[-1].end():]
        if re.search(r'\b(?:a prefeitura|o prefeito|a prefeita|a camara municipal|o presidente da camara) d[aeo] ', tail):
            return False
    if not re.search(r'\b(?:abert[au]\w*|realiza\w*)\b.{0,310}\bconcurso publico\b', after):
        return False
    if _PERMANENT.search(head[:2600]):
        return True
    # Some statutes call permanent staff a categoria funcional. Require the actual
    # appointment rule as well as an advertised place in the personnel establishment.
    return bool(_CAREER_STAFF.search(after) and any(_APPOINT.search(line) for line in lines))


def _signature(lines, city, uf, year, day, branch):
    location = re.compile(r'^(?:municipio de )?([a-z][a-z \'-]{1,85}?)(?:\s*[-/(]\s*([a-z]{2})\)?)?'
                          r'\s*,\s*(?:em\s+)?(' + _DATE + r')\.?$')
    signed = set()
    role = r'presidente(?: em exercicio)?' if branch == 'legislative' else r'prefeit[oa](?: municipal)?'
    chamber = r'camara(?: municipal| legislativa)?(?: de vereadores)?'
    local_office = chamber if branch == 'legislative' else r'prefeitura(?: municipal)?'
    exact = local_office + r' (?:do municipio )?d[aeo] ' + re.escape(city) + r'(?:\s*[-/]\s*[a-z]{2})?'
    office_title = (r'(?: da ' + local_office + r'(?: (?:do municipio )?d[aeo] ' + re.escape(city) +
                    r')?| do poder legislativo(?: municipal)?)?')
    for i, line in enumerate(lines):
        for width in (1, 2):
            stamp = location.fullmatch(' '.join(lines[i:i+width]))
            if not stamp or stamp[2] and _UF_CODES.get(stamp[2]) != uf:
                continue
            names = [s for s in lines[i+width:i+width+4] if s.strip('_ .-')]
            signers = [' '.join(names[:count]) for count in (1, 2)]
            local = stamp[1] == city
            recognized = any(re.fullmatch(_NAME + ' ' + role + office_title + r'\.?', s) for s in signers)
            office = any(re.fullmatch(_NAME + ' ' + exact + r'\.?', s) for s in signers)
            same_issuer = re.search(r'\b' + exact + r'\b', ' '.join(names[:3]))
            if (local and (recognized or office)) or (same_issuer and re.search(r'\b'+role+r'\b', signers[-1])):
                signed.update(dates(stamp[3]))
    if len(signed) == 1:
        only = signed.pop()
        return only if only[:4] == year and only <= day.isoformat() else None
    return None


def qualify(scope, issuer, text, day, source, publisher_title):
    """Return an opening only when the title, employer, permanent posts and dated signature agree."""
    if (not isinstance(scope, str) or not applicable(scope) or not scope.startswith('municipal:')
            or not isinstance(issuer, str) or not isinstance(text, str) or not text or type(day) is not date
            or not isinstance(source, dict) or not isinstance(publisher_title, str)):
        return None
    party = _party(scope, issuer)
    city, authority = _municipal_issuer(issuer, party['power'])
    lines = [normalized(v.replace('№','Nº')) for v in text.splitlines() if v.strip()]
    head = ' '.join(lines)[:6000]
    identifier = _identity(normalized(publisher_title), head)
    if (not identifier or _TEMP.search(head) or any(_TEMP.search(line) for line in lines)
            or not _opens(head, lines, authority, city, party['power'])):
        return None
    signed = _signature(lines, city, party['jurisdiction_uf'], identifier.split('/')[1], day, party['power'])
    if not signed:
        return None
    identity = dict(issuer_id=party['institution_id'], kind='edital', identifier=identifier, signed_on=signed)
    evidence = dict(identity=identity, references=[], beneficiary=party, lifecycle='edital_published',
                    published_on=day.isoformat(), source=source, facts={'it_status':'unresolved'})
    validate_evidence(evidence)
    return evidence
