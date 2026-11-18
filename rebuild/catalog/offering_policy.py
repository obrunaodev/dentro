"""Read one role and its statutory regime from exact reviewed ranges on the qualified DOU page."""

from itertools import groupby
import re

from rebuild.institutions.source import canonical, digest
from .act_identity_policy import _printed_line


_LABEL = r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9 ()'./,–-]{0,95}?"
_ROLE = re.compile(rf'CARGO (?P<code>[1-9][0-9]{{0,3}}): (?P<title>{_LABEL}) [-–—] ÁREA: '
                   rf'(?P<area>{_LABEL}) [-–—] ESPECIALIDADE: (?P<specialty>{_LABEL})',re.I)
_OTHER_ROLE = re.compile(rf'CARGO (?P<code>[1-9][0-9]{{0,3}}): {_LABEL}'
                         rf'(?: [-–—] ÁREA: {_LABEL}(?: [-–—] SEM ESPECIALIDADE)?)?',re.I)
_PARAGRAPH = r'[1-9][0-9]{0,2}(?:\.[0-9]{1,3}){1,4}\.?'
_NEXT_PARAGRAPH = re.compile(rf'^(?P<number>{_PARAGRAPH}) ')
_SECTION = re.compile(
    r'^[1-9][0-9]{0,2}(?:\.[0-9]{1,3}){0,4}\.? (?:D[AO]S? |DE )?'
    r'(?:DISPOSIÇÕES|CARGOS|REQUISITOS|VAGAS|INSCRIÇ(?:ÃO|ÕES)|ETAPAS|PROVAS|NÍVEL)(?: .+)?$',
)
_ITEM = re.compile(r'^[a-z]\) ',re.I)
_ADMINISTRATIVE = re.compile(
    r'^(?:o cronograma|a inscrição|as inscrições|a divulgação|a publicação|as datas|os horários|'
    r'os locais|o endereço eletrônico|as demais informações|as demais condições)\b',re.I,
)
_REGIME_ISSUE = re.compile(
    r'\b(?:salvo|excet\w*|ressalv\w*|exceç\w*|exclu\w*|dispens\w*|celetis\w*|clt|trabalhis\w*|'
    r'regim\w*|estatut\w*|víncul\w*|nomea\w*|contrat\w*|admiss\w*|provimento|emprego público|'
    r'leis?|somente|apenas|exclusiv\w*|restrit\w*|diferent\w*|divers[oa]s?|alternativ\w*|inaplic\w*|não|'
    r'(?:normas?|regras?|condiç(?:ão|ões)) própri[oa]s?)\b',re.I,
)
_LAW = r'Lei (?:Federal )?n(?:\.)?[º°] 8\.112(?:/1990|, de 11 de dezembro de 1990)'
_REGIME = re.compile(
    rf'(?P<intro>{_PARAGRAPH} (?:Os )?(?:candidatos nomeados|servidores nomeados|nomeados) '
    r'(?:estarão subordinados ao|serão subordinados ao|ficarão submetidos ao|serão regidos pelo|'
    r'estarão sujeitos ao) Regime Jurídico Único) '
    r'(?:dos Servidores Civis da União(?:, das Autarquias e das Fundações Públicas Federais)?|federal)'
    rf'(?: \((?P<parenthetical>{_LAW})(?:, e suas alterações)?\)|'
    rf', (?:nos termos da|conforme a) (?P<operative>{_LAW})(?:, e suas alterações)?)'
    r'(?: e pela Lei Federal n(?:\.)?[º°] [0-9.]{1,12}(?:, de [0-9]{1,2} de [a-zç]{3,9} de [0-9]{4})?'
    r'(?:, e suas alterações)?)?\.',re.I,
)
_ROLE_BODY = re.compile(
    r'^(?:REQUISITOS?|ATRIBUIÇÕES|DESCRIÇÃO(?: SUMÁRIA DAS ATIVIDADES)?|REMUNERAÇÃO|'
    r'JORNADA(?: DE TRABALHO)?|VAGAS|LOTAÇÃO):',re.I,
)
_COMPETING = re.compile(
    r'^(?:(?:EDITAL|PORTARIA|RESOLUÇÃO|ATO|AVISO|RETIFICAÇÃO|DESPACHO|EXTRATO|COMUNICADO|ANEXO)\b|'
    r'[0-9]{1,3}[º°] CONCURSO PÚBLICO\b|(?:O|A) (?:PRESIDENTE|DIRETOR[A]?|SECRETÁRI[OA]|PROCURADOR[A]?)\b|'
    r'(?:TRIBUNAL|MINISTÉRIO|SECRETARIA|INSTITUTO|CÂMARA|PROCURADORIA|PREFEITURA|CONSELHO|'
    r'CORREGEDORIA|DEPARTAMENTO|UNIVERSIDADE|FUNDAÇÃO|ASSEMBLEIA LEGISLATIVA|GOVERNO)\b)',re.I,
)
_CONNECTORS = frozenset(('a','as','ao','aos','com','da','das','de','do','dos','e','em','o','os','para','por'))
_APPLICABILITY_WORDS = 768
_APPLICABILITY_BYTES = 4096


def _words(scope):
    fragments = scope['fragments']
    if len(fragments)!=1 or fragments[0]['part']!=0:
        return None
    return ' '.join(word['text'] for word in fragments[0]['words'])


def _evidence(qualification_id, scope, literal):
    source = scope['proof']['source']
    return {'version':1,'scope_id':scope['scope_id'],'source':source,'qualification_id':qualification_id,
            'literal_sha256':digest(canonical(literal))}


def _label(value):
    if not value.isupper():
        return value
    return ' '.join(word.lower() if index and word.lower() in _CONNECTORS else word.title()
                    for index,word in enumerate(value.split()))


def derive_role(qualification_id, policy, scope):
    """Read an exactly approved numbered role heading from its qualified native words."""
    reader = policy['reader']
    literal = _words(scope)
    if (reader['page_digest']!=scope['proof']['source']['document_digest']
            or literal is None or literal not in reader['required_text']):
        return None
    match = _ROLE.fullmatch(literal)
    if match is None or any(match[field]!=match[field].strip() for field in ('title','area','specialty')):
        return None
    designation = {'code':int(match['code']),**{key:_label(match[key]) for key in ('title','area','specialty')}}
    return {**_evidence(qualification_id,scope,literal),'designation':designation}


def derive_regime(qualification_id, policy, scope):
    """Require an approved operative federal appointment clause and law within it."""
    reader = policy['reader']
    literal = _words(scope)
    if (reader['page_digest']!=scope['proof']['source']['document_digest'] or literal is None or len(literal)>1000):
        return None
    match = _REGIME.fullmatch(literal)
    if match is None:
        return None
    law = match['parenthetical'] or match['operative']
    assertions = reader['required_text']
    if (match['intro'] not in assertions and literal not in assertions
            or not any(item in literal and law in item for item in assertions)):
        return None
    return {**_evidence(qualification_id,scope,literal),'admission':'concurso_estatutario','jurisdiction':'federal'}


def _printed_rows(words, first, stop):
    corridor = words[first:stop]
    rows = [(top,list(line)) for top,line in groupby(corridor,lambda word:round(word['bbox'][1]))]
    heights = [top for top,_ in rows]
    if not heights or heights!=sorted(set(heights)):
        return None
    top = min(word['bbox'][1] for word in rows[0][1])
    bottom = max(word['bbox'][1] for word in rows[-1][1])
    if any(top-1<=word['bbox'][1]<=bottom+1 and not first<=word['order']<stop for word in words):
        return None
    return [line for _,line in rows]


def _flow(lines, anchor):
    base = anchor[0]['bbox']
    font_height = base[3]-base[1]
    previous_top = base[1]
    for line in lines:
        box = line[0]['bbox']
        if (abs(box[0]-base[0])>max(12,5*font_height)
                or not max(1,0.4*font_height)<=box[1]-previous_top<=max(32,3*font_height)
                or not _printed_line([(1,word) for word in line])
                or any(not -1<=right['bbox'][0]-left['bbox'][2]<=max(16,2*font_height)
                       for left,right in zip(line,line[1:]))):
            return False
        previous_top = box[1]
    return True


def _role_number(text):
    match = _ROLE.fullmatch(text) or _OTHER_ROLE.fullmatch(text)
    return int(match['code']) if match is not None else None


def _printed_flow(rows, previous):
    right = max(line[-1]['bbox'][2] for line in (previous,*rows))
    for line in rows:
        text = _text(line)
        if _COMPETING.match(text):
            return False
        structured = (_role_number(text) is not None or _SECTION.fullmatch(text) or _ROLE_BODY.match(text))
        if not structured:
            prior = previous[-1]['bbox']
            # A new capitalized line needs a structural marker even after a full-width line.
            wrapped = ((text[0].islower() or text[0].isdigit()) and right-prior[2]<=max(42,5*(prior[3]-prior[1]))
                       and not previous[-1]['text'].endswith(('.',':',';','!','?')))
            if text.isupper() or not (_NEXT_PARAGRAPH.match(text) or _ITEM.match(text) or wrapped):
                return False
        previous = line
    return True


def _text(line):
    return ' '.join(word['text'] for word in line)


def _next_line(words, start):
    row = next(groupby(words[start:],lambda word:round(word['bbox'][1])),None)
    return [] if row is None else list(row[1])


def same_opening_block(words, opening, role):
    """Prove complete physical role heading in a continuous same-page opening block."""
    first,stop = opening['start'],role['stop']
    if not first<opening['stop']<=role['start']<stop<len(words):
        return False
    rows = _printed_rows(words,first,stop)
    if rows is None:
        return False
    starts = {line[0]['order']:index for index,line in enumerate(rows)}
    ends = {line[-1]['order']+1:index for index,line in enumerate(rows)}
    if opening['stop'] not in ends or starts.get(role['start'])!=len(rows)-1:
        return False
    declaration = ends[opening['stop']]
    continuation = rows[declaration+1:]
    if not _flow(continuation,rows[declaration]) or not _printed_flow(continuation,rows[declaration]):
        return False
    following = _next_line(words,stop)
    text = _text(following)
    return (_flow([following],rows[-1]) and (_ROLE_BODY.match(text) is not None
            or _NEXT_PARAGRAPH.match(text) is not None or _role_number(text) is not None))


def _following_role(words, role, limit):
    code = _role_number(_text(words[role['start']:role['stop']]))
    for _,group in groupby(words[role['stop']:limit],lambda word:round(word['bbox'][1])):
        row = list(group)
        if row[0]['text'].casefold()!='cargo':
            continue
        if _role_number(_text(row))!=code+1:
            return None
        return row[0]['order'],row[-1]['order']+1
    return None


def _neutral_statute_context(rows, first, end, selected):
    if any(_REGIME_ISSUE.search(' '.join(part)) for part in (rows[:first],rows[end:])):
        return False
    for index,line in enumerate(rows):
        if first<=index<end:
            continue
        marker = _NEXT_PARAGRAPH.match(line)
        if index>=selected and marker is not None:
            return False
        if marker is not None and not _SECTION.fullmatch(line) and not _ADMINISTRATIVE.match(line[marker.end():]):
            return False
    return True


def regime_applies_to_role(words, opening, role, regime, assertions):
    """Require approved complete applicability through a proved following role boundary."""
    first = opening['stop']
    following = _following_role(words,role,first+_APPLICABILITY_WORDS)
    if following is None:
        return False
    boundary,stop = following
    next_body = _next_line(words,stop)
    if _ROLE_BODY.match(_text(next_body)) is None:
        return False
    rows = _printed_rows(words,first,stop)
    if rows is None or not _flow(rows[1:]+[next_body],rows[0]):
        return False
    texts = [_text(line) for line in rows]
    scope = ' '.join(texts[:-1])
    if len(scope.encode())>_APPLICABILITY_BYTES or scope not in assertions or not _printed_flow(rows[1:],rows[0]):
        return False
    starts = {line[0]['order']:index for index,line in enumerate(rows)}
    start,end = starts.get(regime['start']),starts.get(regime['stop'])
    if start is None or end is None or start>=end or role['start'] not in starts or starts.get(boundary)!=len(rows)-1:
        return False
    selected = starts[role['start']]
    if end>=selected or any(_role_number(text) is not None for text in texts[:start]):
        return False
    next_item = _NEXT_PARAGRAPH.match(texts[end])
    if next_item is None:
        return False
    marker = tuple(map(int,words[regime['start']]['text'].rstrip('.').split('.')))
    successor = tuple(map(int,next_item['number'].rstrip('.').split('.')))
    return successor==(*marker[:-1],marker[-1]+1) and _neutral_statute_context(texts[:-1],start,end,selected)
