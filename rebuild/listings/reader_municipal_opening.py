"""Recognize municipal concurso openings and explicitly referenced updates."""

from datetime import date
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.catalog.edition_full_allocation import _UF_CODES
from rebuild.catalog.edition_opening_policy import _ACT, _MONTHS
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import canonical, digest
from rebuild.listings import reader_compound_opening
from rebuild.listings.scope_policy import applicable
from rebuild.listings.reader_statutory_opening import statutory_identity


_DATE = r'(?:[0-3]?[0-9] de (?:' + '|'.join(_MONTHS) + r') de [0-9]{4}|[0-9]{2}/[0-9]{2}/[0-9]{4})'
_HEADING = re.compile(r'\bedital(?: de (?:abertura(?: de inscricoes)?|concurso publico))?\s*'
                      r'(?:n[.º°o]*\s*)?(\d{1,5})\s*/\s*(20\d{2})\b')
_OPENS = re.compile(r'\b(?:tornam? public[ao] (?:a realizacao (?:de|do)|a abertura (?:de|do)|'
                    r'a abertura das inscricoes para (?:o )?|que realizara[m]?)|'
                    r'(?:declara[m]?|estao) abertas as inscricoes para (?:o )?)\s*concurso publico\b')
_NUMBERED_OPENING = re.compile(r'\btorna[m]? publico o edital de concurso publico (?:n[.º°o]*\s*)?'
                               r'(\d{1,5})\s*/\s*(20\d{2}) de abertura de concurso publico\b')
_PERMANENT = re.compile(r'\b(?:provimento (?:de )?(?:cargos? )?efetivos?|cargos? efetivos?|cargos? de (?:provimento|carater) efetivo'
                        r'|empregos? publicos? (?:permanentes?|efetivos?|celetistas?))\b')
_TEMPORARY = re.compile(r'\b(?:processo seletivo simplificado|contratacao (?:por tempo determinado|temporaria))\b')


def _municipal_issuer(label, branch):
    chamber = r'camara(?: municipal| legislativa)?(?: de vereadores)?(?: do municipio)?'
    stem = r'(?:prefeitura(?: municipal)?|municipio)' if branch == 'executive' else chamber
    match = re.fullmatch(stem + r' (d[aeo] .+)', normalized(label))
    if not match:
        raise ValueError('The verified entity is not a direct municipal issuer')
    place = match[1]
    subject = (r'(?:(?:prefeit[oa]|prefeitura)(?: municipal)?(?: do municipio)?|municipio)'
               if branch == 'executive' else r'(?:presidente da )?' + chamber)
    pattern = re.compile(r'\b' + subject + ' ' + re.escape(place) +
                         r'(?=\s*(?:[,.;:\-–/]|no uso\b|torna\b|informa\b|declara\b))')
    return place.split(' ', 1)[1], pattern


def _is_operative_subject(authority, clause):
    for match in authority.finditer(clause):
        # A partner, recipient or funding body mentioned before a verb is not its issuer.
        if not re.search(r'\b(?:com|para|pela|pelo|pelo apoio d[ao]|parceria (?:da|do)|'
                         r'junto [ao]|por interm[eé]dio d[ao])(?: [oa])?\s*$',
                         clause[:match.start()]):
            return True
    return False


def _signed_on(body, heading, city, published, *, signatures=()):
    local = re.escape(city) + r'(?:\s*[-/(]\s*[a-z]{2}\)?)?,\s*'
    printed = re.match(r'\s*,?\s*(?:' + local + r')?(?:de\s+)?(' + _DATE + r')\b', body[heading.end():])
    signature = re.findall(r'\b' + re.escape(city) + r'(?:\s*[-/(]\s*[a-z]{2}\)?)?,\s*('
                           + _DATE + r')\b', body[-1800:])
    stamps = set().union(*(dates(value) for value in [*signature, *signatures, *([printed[1]] if printed else [])]))
    if (len(stamps) != 1 or next(iter(stamps)) > published.isoformat()
            or next(iter(stamps))[:4] != heading[2]):
        raise ValueError('Opening lacks one printed signing date consistent with its official publication')
    return stamps.pop()


def _signed_pages(text, city, authority, uf):
    # A long edital can be signed before the annexes. Dates in schedules and example forms
    # are not signatures; require the local signatory's title immediately below the date.
    signature = re.compile(r'^' + re.escape(city) + r'(?:\s*[-/(]\s*([a-z]{2})\)?)?,\s*(' + _DATE + r')\.?$')
    for page in text.split('\f'):
        lines = [normalized(line) for line in page.splitlines() if line.strip(' \t\r_')]
        for idx, line in enumerate(lines):
            if re.match(r'^anexo (?:[ivxlcdm]+|\d+)\s*[-–—:]', line):
                return
            match = signature.fullmatch(line)
            if (match and idx + 2 < len(lines) and len(lines[idx+1].split()) in range(2, 11)
                    and authority.search(lines[idx+2]) and re.match(r'^(?:prefeit[oa]|presidente)', lines[idx+2])):
                if match[1] and _UF_CODES.get(match[1]) != uf:
                    raise ValueError('Printed signing location conflicts with the enrolled UF')
                yield match[2]


_CITED_OPENING = re.compile(r'\bregid[oa] pel[oa] edital\s+(?:n[.º°o]*\s*)?(\d{1,5})\s*/\s*(20\d{2})'
                            r'\s*,\s*(?:de\s+)?(' + _DATE + r')\b')
_CALL = re.compile(r'\bconvoca[m]? (?:os |as )?candidat[oa]s?\b')
_AMENDS = re.compile(r'\b(?:(?:decide[m]?|resolve[m]?) retificar|retifica[m]?) o edital\s+'
                     r'(?:n[.º°o]*\s*)?(\d{1,5})\s*/\s*(20\d{2})\s*,\s*(?:de\s+)?(' + _DATE + r')\b')


def _amendment(head, tail, heading, city, authority, issuer_id, source, published):
    changes = list(_AMENDS.finditer(head))
    if (len(changes) != 1 or 'concurso publico' not in head or
            not _is_operative_subject(authority,head[max(0,changes[0].start()-450):changes[0].start()])):
        raise ValueError('Amendment lacks an operative issuer and a unique dated opening reference')
    change, = changes
    cited = re.match(r'\s*,\s*(?:de\s+)?(' + _DATE + r')\b', head[heading.end():])
    if (not cited or (int(change[1]),change[2]) != (int(heading[1]),heading[2])
            or dates(cited[1]) != dates(change[3])):
        raise ValueError('Amendment heading and operative parent reference disagree')
    parent_day, = dates(change[3])
    footer = re.findall(r'\b' + re.escape(city) + r'\s*(?:[-/(]\s*[a-z]{2}\)?)?,\s*('
                        + _DATE + r')\b', tail)
    signing = set().union(*(dates(stamp) for stamp in footer))
    if len(signing) != 1:
        raise ValueError('Unnumbered amendment lacks one independent municipal signing date')
    signed = signing.pop()
    codes = set(re.findall(r'\bcodigo identificador\s*:\s*([a-z0-9]{4,32})\b', tail))
    if (len(codes) != 1 or codes != {urlsplit(source['url']).path.rsplit('/', 1)[-1].lower()}
            or not parent_day <= signed <= published.isoformat() or parent_day[:4] != change[2]):
        raise ValueError('Amendment dates or individual official publication identifier are unverified')
    parent = dict(issuer_id=issuer_id, kind='edital', identifier=f'{int(change[1])}/{change[2]}', signed_on=parent_day)
    return codes.pop().upper(), signed, [parent]


def _convocation(head, heading, city, authority, issuer_id, published):
    calls = list(_CALL.finditer(head))
    if (not calls or not _is_operative_subject(authority,head[max(0,calls[0].start()-450):calls[0].start()])
            or 'concurso publico' not in head[:calls[0].end()]):
        raise ValueError('Convocation lacks an operative municipal concurso declaration')
    cited = {(int(number), year, date) for number, year, stamp in _CITED_OPENING.findall(head)
             for date in dates(stamp)}
    if len(cited) != 1:
        raise ValueError('Convocation requires one explicitly dated parent opening')
    signed = _signed_on(head, heading, city, published)
    number, year, stamp = cited.pop()
    if number == 0 or year != stamp[:4] or stamp >= signed:
        raise ValueError('Convocation parent and signing dates conflict')
    parent = dict(issuer_id=issuer_id, kind='edital', identifier=f'{number}/{year}', signed_on=stamp)
    return 'convocacao', signed, [parent], None


def qualify(scope, issuer, text, published, source):
    """Qualify a permanent municipal opening or a correction or convocation explicitly citing it."""
    if (not applicable(scope) or not scope.startswith('municipal:') or not isinstance(issuer,str)
            or not isinstance(text,str) or not text or type(published) is not date or not isinstance(source,dict)):
        raise ValueError('A scoped municipal original with a dated publication is required')
    level, branch, uf, city_id = scope.split(':')
    city, authority = _municipal_issuer(issuer, branch)
    head = normalized(text[:5000])
    footer = normalized(text[-1800:])
    for location in re.findall(r'\b' + re.escape(city) + r'\s*[-/(]\s*([a-z]{2})\)?\s*,\s*\d', head + ' ' + footer):
        if _UF_CODES.get(location) != uf:
            raise ValueError('Printed municipal signing location conflicts with the enrolled UF')
    compound = reader_compound_opening.TITLE.match(head)
    heading = compound or _HEADING.search(head[:600])
    if heading is None or (not compound and not int(heading[1])) or _TEMPORARY.search(head):
        raise ValueError('A unique original opening heading is required')
    territory = dict(level=level, power=branch, jurisdiction_uf=uf, jurisdiction_city=city_id)
    # The same direct municipality can be named "Prefeitura" or "Município" by different publishers.
    institution = 'institution:' + digest(canonical(['municipal-direct-authority', level, branch, uf, city_id]))
    title = head[:heading.end()]
    identifier = None if compound else f'{int(heading[1])}/{heading[2]}'
    if re.search(r'\b(?:revog\w*|anul\w*|suspens\w*|cancel\w*|homolog\w*|resultado)\b', title):
        raise ValueError('An independent outcome or superseding act requires its own verification')
    if compound:
        identifier, signed = reader_compound_opening.identity(text, head, heading, authority, city, uf, published)
        kind, parents, stage = 'edital', [], 'edital_published'
    elif re.search(r'\bretificacao do edital\b', title):
        identifier, signed, parents = _amendment(head, footer, heading, city, authority,
                                                institution, source, published)
        kind, stage = 'retificacao', None
    elif 'convocacao' in title and not re.search(r'\b(?:retific\w*|suspens\w*|cancel\w*|resultado)\b',title):
        kind, signed, parents, stage = _convocation(head, heading, city, authority, institution, published)
    elif separate := statutory_identity(head, heading, text, city, uf, published, executive=branch == 'executive'):
        identifier, signed = separate
        kind, parents, stage = 'edital', [], 'edital_published'
    else:
        _opening(head, heading, authority, city)
        date_text = head if len(text) <= 5000 else head + ' ' + normalized(text[-1800:])
        signatures = _signed_pages(text, city, authority, uf) if '\f' in text else ()
        kind, signed, parents, stage = 'edital', _signed_on(date_text, heading, city, published, signatures=signatures), [], 'edital_published'
    identity = dict(issuer_id=institution, kind=kind, identifier=identifier, signed_on=signed)
    act = dict(identity=identity, references=parents, beneficiary=dict(institution_id=institution, name=issuer, **territory),
               lifecycle=stage, published_on=published.isoformat(), source=source,
               facts={'it_status': 'unresolved'} if not parents else {})
    validate_evidence(act)
    return act


def _opening(head, heading, authority, city):
    declaration = _OPENS.search(head, heading.end())
    if not declaration and (declaration := _NUMBERED_OPENING.search(head, heading.end())):
        offered = head[declaration.end():declaration.end()+450]
        if ((int(declaration[1]), declaration[2]) != (int(heading[1]), heading[2])
                or not re.search(r'quadro permanente de pessoal do municipio d[aeo] ' + re.escape(city) +
                                 r'(?=[.;,]|$)', offered)):
            raise ValueError('Numbered opening does not identify this edital and municipal employer')
        issuer_clause = head[heading.end():declaration.start()]
    else:
        issuer_clause = head[max(0, declaration.start() - 450):declaration.start()] if declaration else ''
    if not declaration or _ACT.search(head[:declaration.start()]):
        raise ValueError('Article lacks an operative original opening declaration')
    if any((int(h[1]),h[2]) != (int(heading[1]),heading[2]) for h in _HEADING.finditer(head[:declaration.start()])):
        raise ValueError('A unique original opening heading is required')
    offered = head[declaration.start():declaration.start() + 600]
    if not _is_operative_subject(authority, issuer_clause) or not _PERMANENT.search(offered):
        raise ValueError('Opening does not bind the verified issuer to a permanent concurso')
    # The operative subject must own the opening. A notice quoting a different employer is a lead.
    if re.search(r'\b(?:em nome de|promovido pel[ao]|para (?:atender|o quadro (?:do|da)))\b', offered):
        raise ValueError('Opening requires independent beneficiary identification')
