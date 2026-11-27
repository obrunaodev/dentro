"""Qualify a whole-concurso homologação from bound municipal originals."""
from datetime import date
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.catalog.edition_full_allocation import _UF_CODES
from rebuild.institutions.source import canonical, digest
from rebuild.listings.reader_ciga_final_roles import ranked_roles, single_classification_role
from rebuild.listings.reader_municipal_opening import _DATE, _municipal_issuer

_NUMBER = r'(?:n[.oº°]*\s*)?(\d{1,5})\s*/\s*(20\d{2})\b'
_CONTEST = r'concurso publico(?:\s*[-–—]\s*| (?:de |do )?edital\s+|\s+)'
_REF = re.compile(r'\b(?:'+_CONTEST+r'|edital\s+)'+_NUMBER)
_CHAMBER = r'camara(?: municipal| legislativa)?(?: de vereadores)?(?: do municipio)?'
_NAME = r"[a-z][a-z'-]*(?: [a-z][a-z'-]*){1,9}"
_LIMIT = re.compile(r'\b(?:parcial\w*|exceto|ressalvad\w*|somente|exclusiv\w*|apenas|restrit\w*|'
                    r'pendente\w*|preliminar|anula\w*|suspens\w*|cancelad\w*|sem efeito|sub judice|'
                    r'minuta|modelo de portaria|retifica\w*|para (?:o cargo|a prova|a etapa)|nao homolog\w*|posterior homologacao)\b')
_GENERAL = re.compile(r'^homologacao do (?:resultado (?:final|definitivo) do )?concurso publico'
                      r'(?: \(ampla concorrencia e pcd\))?$')


def _lines(text):
    if not isinstance(text, str) or not 0 < len(text) <= 16 * 1024 * 1024:
        return []
    return [normalized(line.replace('№', 'Nº')) for line in text.splitlines() if line.strip()]


def _references(text):
    # Publisher XHTML splits "C oncurso P úblico" at style spans inside Article 1.
    text = re.sub(r'\bc ?oncurso p ?ublico\b', 'concurso publico', text)
    return {f'{int(n)}/{y}' for n,y in _REF.findall(text)}


def _chamber(city):
    return _CHAMBER+r' d[aeo] '+re.escape(city).replace(r'\ ', ' ?')


def _context(city, lines, title):
    if not 0 < len(title) <= 200 or not re.search(r'\b(?:homologacao|resultado final)\b', title):
        return None
    text = ' '.join(lines)
    # Formula legends qualify the kind of exam. They do not narrow the approved rankings.
    scope = text.replace('cargo(s) apenas com prova escrita: nota final = npeo,', '')
    if (_LIMIT.search(scope) or _LIMIT.search(title)
            or 'pcd' in title and 'ampla concorrencia e pcd' not in title):
        return None
    parents = _references(text)
    card_refs = _references(title) | {f'{int(n)}/{y}' for n,y in re.findall(r'\bconcurso\s+'+_NUMBER, title)}
    if len(parents) != 1 or card_refs - parents:
        return None
    head = ' '.join(lines[:12])[:3500]
    if not re.search(r'\b'+_chamber(city)+r'\b', head):
        return None
    if not (any(_GENERAL.fullmatch(s) for s in lines[:5]) or
            re.search(r'\b(?:fica homologado o (?:resultado final do )?c ?oncurso p ?ublico|'
                      r'torna publico a homologacao do resultado final referente ao edital de concurso publico|'
                      r'torna-se oficial a classificacao final do concurso publico)\b', head)):
        return None
    return parents.pop()


def finality_candidate(issuer, text, publisher_title, *, published=None, uf=None):
    """Return the printed parent of an official final publication for independent opening lookup."""
    if (not isinstance(issuer, str) or not isinstance(publisher_title, str) or not 0 < len(publisher_title.strip()) <= 200
            or (published is not None and type(published) is not date) or (uf is not None and uf not in _UF_CODES.values())):
        return None
    if not re.fullmatch(_CHAMBER+r' d[aeo] .+', normalized(issuer)):
        return None
    city, _ = _municipal_issuer(issuer, 'legislative')
    lines, title = _lines(text), normalized(publisher_title)
    number = _context(city, lines, title)
    if not number:
        return None
    if _table_heading(lines, city, uf):
        return number
    signature = _signature(lines, city, uf, (published or date.max).isoformat())
    if signature and (_order(lines, city, number, title, signature[0]) or _commission(lines, city)
                      or _ranking_declaration(lines, city, number, title)):
        return number
    return None


def _table_heading(lines, city, uf):
    masthead = re.fullmatch(_chamber(city)+r'(?:/([a-z]{2}))?', lines[0])
    return (len(lines) >= 5 and masthead
            and (not masthead[1] or not uf or _UF_CODES.get(masthead[1]) == uf)
            and re.fullmatch(_CONTEST+_NUMBER, lines[1]) and lines[2].startswith('organizacao: ')
            and _GENERAL.fullmatch(lines[3]))


def _signature(lines, city, uf, published):
    chamber = _chamber(city)
    cabinet = r'gabinete da presidencia da '+_CHAMBER+r'(?: d[aeo])? '+re.escape(city)
    place = r'(?:'+cabinet+r'|(?!gabinete da )'+_NAME+r'|[a-z]+)'
    stamp = re.compile(place+r'(?:\s*[-/(]\s*([a-z]{2})\)?)?,\s*('+_DATE+r')\.?$')
    signatures = set()
    for line, signer, office in zip(lines, lines[1:], lines[2:]):
        found = stamp.fullmatch(line)
        if not found or (found[1] and uf and _UF_CODES.get(found[1]) != uf) or not re.fullmatch(_NAME, signer):
            continue
        signed = dates(found[2])
        if len(signed) != 1 or max(signed) > published:
            continue
        office_match = re.fullmatch(r'presidente(?: da| [-–—]) '+chamber+r'(?:/([a-z]{2}))?',office)
        if office_match and (not office_match[1] or not uf or _UF_CODES.get(office_match[1]) == uf):
            signatures.add((signer, max(signed)))
        if office == 'presidente' and line.startswith('gabinete da presidencia da '):
            signatures.add((signer, max(signed)))
    return signatures.pop() if len(signatures) == 1 else None


def _order(lines, city, parent, title, signer):
    body = ' '.join(lines[:14])
    body = re.sub(r'\bc ?oncurso p ?ublico\b', 'concurso publico', body)
    clause = re.search(r'\b(homologa|resolve): art\.\s*1[º°o]?\s*[-–—]\s*'
                       r'fica homologado o (?:resultado final do )?'+_CONTEST+_NUMBER+
                       r', conforme (anexo\.|resultado final anexado com a presente portaria\.)',body)
    if not clause or f'{int(clause[2])}/{clause[3]}' != parent:
        return None
    if clause[1] == 'resolve':
        own = re.fullmatch(r'portaria\s*'+_NUMBER,lines[0])
        cited = re.match(r'portaria\s*'+_NUMBER,title)
        actor = r'\bo presidente da '+_chamber(city)+r'\s*[-–—]\s*[a-z]{2}, no uso das atribuicoes legais e regimentais, $'
        if (not own or not title.startswith('portaria') or cited and cited.groups() != own.groups()
                or not re.search(actor, body[:clause.start()]) or clause[4] != 'resultado final anexado com a presente portaria.'):
            return None
        # Additional operative articles can limit an otherwise general Article 1.
        following = re.split(r' gabinete da presidencia da ',body[clause.end():],maxsplit=1)
        if len(following) != 2 or not re.fullmatch(r' art\.\s*2[º°o]?\s*[-–—]\s*esta portaria entrara em vigor na data de sua publicacao, ficando revogadas as disposicoes em contrario\.', following[0]):
            return None
    else:
        officer = re.escape(signer)+r', presidente [-–—] '+_chamber(city)+r'/[a-z]{2}, no uso de suas atribuicoes legais e de conformidade com a legislacao vigente, $'
        if not re.search(officer, body[:clause.start()]) or clause[4] != 'anexo.':
            return None
        if re.search(r'\bart\.\s*[2-9]',body[clause.end():]):
            return None
    return clause.group()


def _commission(lines, city):
    actor = (r'^edital de concurso publico '+_NUMBER+r' homologacao do resultado final a '+_chamber(city)+
             r', estado de [a-z ]+, atraves da comissao de acompanhamento do concurso publico, no uso de suas '
             r'atribuicoes legais, e a empresa [a-z ]+, torna publico a homologacao do resultado final '
             r'referente ao edital de concurso publico '+_NUMBER+r', conforme segue:')
    return re.match(actor, ' '.join(lines[:7]))


def _ranking_declaration(lines, city, parent, title):
    label = re.fullmatch(r'homologacao da classificacao final do concurso publico '+_NUMBER+
                         ' '+_chamber(city)+r'(?:/[a-z]{2})?',title)
    declaration = re.search(r'\btorna-se oficial a classificacao final do concurso publico '+_NUMBER+
                            ' da '+_chamber(city)+r'(?:/[a-z]{2})?, conforme lista de classificados por cargo, '
                            r'representado pelo anexo i desta publicacao\.', ' '.join(lines[:10]))
    return (label and declaration and all(f'{int(m[1])}/{m[2]}' == parent for m in (label,declaration))
            and lines[0] == 'publicacao da classificacao final')


def finality_facts(parent, act, opening_text, act_text, publisher_title):
    """Bind an operative homologação or a complete, officially approved ranking to its signed opening."""
    if not all(isinstance(value, dict) for value in (parent, act)) or not isinstance(publisher_title, str):
        return {}
    party = parent['beneficiary']
    if (party['level'] != 'municipal' or party['power'] != 'legislative' or parent['lifecycle'] != 'edital_published'
            or act['beneficiary'] != party or act['identity']['issuer_id'] != parent['identity']['issuer_id']
            or act['identity']['kind'] != 'publicacao' or act['references'] != [parent['identity']]
            or parent['published_on'] > act['published_on']):
        return {}
    title, lines = normalized(publisher_title), _lines(act_text)
    city, _ = _municipal_issuer(party['name'], party['power'])
    number = parent['identity']['identifier']
    if _context(city, lines, title) != number:
        return {}
    signature = _signature(lines, city, party['jurisdiction_uf'], act['published_on'])
    if signature and signature[1] < parent['identity']['signed_on']:
        return {}
    order = _order(lines, city, number, title, signature[0]) if signature else None
    if order:
        basis, evidence = 'operative_declaration', [order, signature]
    else:
        opening = _lines(opening_text)
        approved = signature and _ranking_declaration(lines, city, number, title)
        roles = single_classification_role(opening, lines) if approved else None
        masthead = _table_heading(lines, city, party['jurisdiction_uf'])
        commission = _commission(lines, city) if signature else None
        if commission:
            company = re.search(r'\be a empresa ([a-z ]+), torna publico', commission.group())[1]
            if not any('com execucao tecnico-administrativa da empresa '+company+',' in line for line in opening):
                return {}
        if not roles and (masthead or commission):
            roles = ranked_roles(opening, lines, city)
        if not roles:
            return {}
        basis, evidence = 'all_opening_roles', [roles, signature]
    opening_sha, act_sha = [a['source']['document_digest'] for a in (parent, act)]
    proof = digest(canonical([basis, parent['identity'], opening_sha, act_sha, title, evidence]))
    return {'whole_homologation': dict(basis=basis, opening_document=opening_sha, act_document=act_sha, proof_digest=proof)}
