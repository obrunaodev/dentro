"""Read one role and its statutory regime from exact reviewed ranges on the qualified DOU page."""

from itertools import groupby
import re

from rebuild.institutions.source import canonical, digest
from .act_identity_policy import _printed_line


_LABEL = r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9 ()'./,–-]{0,95}?"
_ROLE = re.compile(rf'CARGO (?P<code>[1-9][0-9]{{0,3}}): (?P<title>{_LABEL}) [-–—] ÁREA: '
                   rf'(?P<area>{_LABEL}) [-–—] ESPECIALIDADE: (?P<specialty>{_LABEL})',re.I)
_CARGO = re.compile(r'^CARGO [1-9][0-9]{0,3}:',re.I)
_PARAGRAPH = r'[1-9][0-9]{0,2}(?:\.[0-9]{1,3}){1,4}\.?'
_NEXT_PARAGRAPH = re.compile(rf'^(?P<number>{_PARAGRAPH}) ')
_EXCEPTION = re.compile(
    r'^(?:salvo|exceto|ressalvad[oa]s?|com exceção|excetuam-se|ficam? ressalvad[oa]s?\b|'
    r'(?:o disposto|esta regra|este regime)\b[^.]{0,80}\bnão se aplica)\b',re.I,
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
    r'^(?:(?:EDITAL|PORTARIA|RESOLUÇÃO|ATO|AVISO|RETIFICAÇÃO|DESPACHO)(?:\s|$)|'
    r'[0-9]{1,3}[º°] CONCURSO PÚBLICO\b|(?:O|A) (?:PRESIDENTE|DIRETOR[A]?|SECRETÁRI[OA]|PROCURADOR[A]?)\b|'
    r'(?:TRIBUNAL|MINISTÉRIO|SECRETARIA|INSTITUTO|CÂMARA|PROCURADORIA|PREFEITURA|CONSELHO|'
    r'CORREGEDORIA|DEPARTAMENTO|UNIVERSIDADE|FUNDAÇÃO|ASSEMBLEIA LEGISLATIVA|GOVERNO)\b)',re.I,
)
_CONNECTORS = frozenset(('a','as','ao','aos','com','da','das','de','do','dos','e','em','o','os','para','por'))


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


def same_opening_block(words, opening, role, regime):
    """Prove complete physical ranges in a continuous same-page opening block."""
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
    texts = [' '.join(word['text'] for word in line) for line in continuation]
    if not _flow(continuation,rows[declaration]) or any(_COMPETING.match(text) for text in texts):
        return False
    next_role = ' '.join(word['text'] for word in words[stop:stop+8])
    if (not _flow([words[stop:stop+1]],rows[-1])
            or not (_ROLE_BODY.match(next_role) or _CARGO.match(next_role) or _NEXT_PARAGRAPH.match(next_role))):
        return False
    if regime is None:
        return True
    start,end = regime['start'],regime['stop']
    if not (opening['stop']<=start<end<=role['start'] and start in starts and end in ends and end in starts):
        return False
    following = texts[starts[end]-declaration-1]
    next_item = _NEXT_PARAGRAPH.match(following)
    if next_item is None:
        return False
    marker = tuple(map(int,words[start]['text'].rstrip('.').split('.')))
    successor = tuple(map(int,next_item['number'].rstrip('.').split('.')))
    return (successor==(*marker[:-1],marker[-1]+1) and _EXCEPTION.match(following[next_item.end():]) is None
            and not any(_CARGO.match(text) for text in texts[:starts[start]-declaration-1]))
