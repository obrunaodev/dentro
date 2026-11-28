"""Read one role and its statutory regime from exact reviewed ranges on the qualified DOU page."""

from itertools import groupby
import re

from rebuild.core.encoding import canonical, digest
from rebuild.catalog.act_identity_policy import _printed_line


_LABEL = r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9 ()'./,–-]{0,95}?"
_ROLE_HEAD = rf'CARGO (?P<code>[1-9][0-9]{{0,3}}): (?P<title>{_LABEL}) [-–—] '
_ROLE = re.compile(_ROLE_HEAD + 'ÁREA: '
                   rf'(?P<area>{_LABEL}) [-–—] ESPECIALIDADE: (?P<specialty>{_LABEL})',re.I)
_SPECIALTY_ROLE = re.compile(_ROLE_HEAD + rf'ESPECIALIDADE: (?P<specialty>{_LABEL})',re.I)
_NUMBERED_ROLE = re.compile(
    rf'(?P<group>[1-9][0-9]{{0,2}}\.[1-9][0-9]{{0,2}})\.(?P<ordinal>[1-9][0-9]{{0,3}}) '
    + _SPECIALTY_ROLE.pattern, re.I,
)
_NUMBERED_GROUP = re.compile(rf'(?P<group>[1-9][0-9]{{0,2}}\.[1-9][0-9]{{0,2}}) '
                             rf'(?P<title>{_LABEL}) [-–—] TODAS AS ESPECIALIDADES',re.I)
_SUBSIDY = re.compile(r'SUBSÍDIO INICIAL: R\$ [0-9.]+,[0-9]{2}\b')
_OTHER_ROLE = re.compile(rf'CARGO (?P<code>[1-9][0-9]{{0,3}}): {_LABEL}'
                         rf'(?: [-–—] ÁREA: {_LABEL}(?: [-–—] SEM ESPECIALIDADE)?)?',re.I)
_PARAGRAPH = r'[1-9][0-9]{0,2}(?:\.[0-9]{1,3}){1,4}\.?'
_ROLE_START = re.compile(rf'^(?:{_PARAGRAPH} )?CARGO\b',re.I)
_NEXT_PARAGRAPH = re.compile(rf'^(?P<number>{_PARAGRAPH}) ')
_SECTION_NUMBER = r'[1-9][0-9]{0,2}(?:\.[0-9]{1,3}){0,4}\.?'
_SECTION = re.compile(
    rf'^{_SECTION_NUMBER} (?:D[AO]S? |DE )?'
    r'(?:DISPOSIÇÕES|CARGOS|REQUISITOS|VAGAS|INSCRIÇ(?:ÃO|ÕES)|ETAPAS|PROVAS|NÍVEL)(?: .+)?$',
)
_ITEM = re.compile(r'^[a-z]\) ',re.I)
_NEUTRAL_SECTION = re.compile(
    rf'{_SECTION_NUMBER} (?:DAS DISPOSIÇÕES (?:GERAIS|PRELIMINARES)|DOS CARGOS|DAS VAGAS|DOS REQUISITOS|'
    r'NÍVEL (?:SUPERIOR|MÉDIO|TÉCNICO))',
)
_NEUTRAL_SCHEDULE = re.compile(rf'{_PARAGRAPH} O cronograma será divulgado no portal(?: oficial)?\.',re.I)
_NEUTRAL_FIELD = re.compile(
    r'(?:REQUISITOS?: (?:(?:ensino|formação) (?:médio|superior)(?: complet[oa])?|experiência comprovada)|'
    r'REMUNERAÇÃO: R\$ (?:[1-9][0-9]{0,2}(?:\.[0-9]{3}){0,2}|[1-9][0-9]{3,8}),[0-9]{2}|'
    r'JORNADA(?: DE TRABALHO)?: [1-9][0-9]? horas semanais|VAGAS: [1-9][0-9]{0,3})\.?',re.I,
)
_LAW = r'Lei (?:Federal )?n(?:\.)?[º°] 8\.112(?:/1990|, de 11 de dezembro de 1990)'
_GENERAL_REGIME = re.compile(
    rf'(?P<intro>{_PARAGRAPH} (?:Os )?(?:candidatos nomeados|servidores nomeados|nomeados) '
    r'(?:estarão subordinados ao|serão subordinados ao|ficarão submetidos ao|serão regidos pelo|'
    r'estarão sujeitos ao) Regime Jurídico Único) '
    r'(?:dos Servidores Civis da União(?:, das Autarquias e das Fundações Públicas Federais)?|federal)'
    rf'(?: \((?P<parenthetical>{_LAW})(?:, e suas alterações)?\)|'
    rf', (?:nos termos da|conforme a) (?P<operative>{_LAW})(?:, e suas alterações)?)'
    r'(?P<secondary> e pela Lei Federal n(?:\.)?[º°] [0-9.]{1,12}(?:, de [0-9]{1,2} de [a-zç]{3,9} de [0-9]{4})?'
    r'(?:, e suas alterações)?)?\.',re.I,
)
_ROLE_REGIME = re.compile(
    rf'REGIME JURÍDICO: (?:Regime Jurídico Único federal|Estatutário federal)'
    rf'(?: \({_LAW}\)|, nos termos da {_LAW})\.',re.I,
)
_ROLE_BODY = re.compile(
    r'^(?:REQUISITOS?|ATRIBUIÇÕES|DESCRIÇÃO(?: SUMÁRIA DAS ATIVIDADES)?|REMUNERAÇÃO|'
    r'JORNADA(?: DE TRABALHO)?|VAGAS|LOTAÇÃO|REGIME JURÍDICO):',re.I,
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
_NUMBERED_SIBLING_WORDS = 768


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


def _numbered_heading(literal):
    match = _NUMBERED_ROLE.fullmatch(literal)
    return match if match is not None and match['ordinal']==match['code'] else None


def derive_role(qualification_id, policy, scope):
    """Read an exactly approved numbered role heading from its qualified native words."""
    reader = policy['reader']
    literal = _words(scope)
    if reader['page_digest']!=scope['proof']['source']['document_digest'] or literal is None:
        return None
    numbered = _numbered_heading(literal)
    # The qualification checks the caption text; the native checkpoint proves the printed prefix.
    caption = literal.partition(' ')[2] if numbered else literal
    if caption not in reader['required_text']:
        return None
    match = numbered or _ROLE.fullmatch(literal) or _SPECIALTY_ROLE.fullmatch(literal)
    if match is None:
        return None
    labels = match.groupdict()
    code = int(labels.pop('code'))
    evidence = _evidence(qualification_id,scope,literal)
    if 'group' in labels:
        evidence['numbered_heading'] = f"{labels['group']}.{labels['ordinal']}"
        del labels['group'],labels['ordinal']
    if any(value!=value.strip() for value in labels.values()):
        return None
    designation = {'code':code,'area':None,**{key:_label(value) for key,value in labels.items()}}
    return {**evidence,'designation':designation}


def derive_regime(qualification_id, policy, scope):
    """Require approved printed federal regime evidence before testing role applicability."""
    reader = policy['reader']
    literal = _words(scope)
    if (reader['page_digest']!=scope['proof']['source']['document_digest'] or literal is None or len(literal)>1000):
        return None
    assertions = reader['required_text']
    if _ROLE_REGIME.fullmatch(literal):
        return _evidence(qualification_id,scope,literal) if literal in assertions else None
    match = _GENERAL_REGIME.fullmatch(literal)
    if match is None:
        return None
    law = match['parenthetical'] or match['operative']
    if (match['intro'] not in assertions and literal not in assertions
            or not any(item in literal and law in item for item in assertions)):
        return None
    return _evidence(qualification_id,scope,literal)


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


def _printed_flow(rows, previous, *, group_fields=False):
    right = max(line[-1]['bbox'][2] for line in (previous,*rows))
    for line in rows:
        text = _text(line)
        if _COMPETING.match(text):
            return False
        # The last row is the selected heading. Keep the preceding context grammar unchanged.
        selected_role = line is rows[-1] and _SPECIALTY_ROLE.fullmatch(text) is not None
        structured = (selected_role or _role_number(text) is not None or _SECTION.fullmatch(text) or _ROLE_BODY.match(text)
                      or group_fields and _SUBSIDY.match(text))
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


def _numbered_group_context(rows, previous, selected):
    heading = next((index for index,line in enumerate(rows) if _NUMBERED_GROUP.fullmatch(_text(line))),None)
    if heading is None or heading==0:
        return None
    group = _NUMBERED_GROUP.fullmatch(_text(rows[heading]))
    section = group['group'].split('.')[0]
    if ((group['group'],group['title'].casefold()) != (selected['group'],selected['title'].casefold())
            or _text(rows[heading-1]).casefold() != f'{section} dos cargos'
            or not _printed_flow(rows[:heading],previous)):
        return None
    first = next((index for index in range(heading+1,len(rows)) if _numbered_heading(_text(rows[index]))),None)
    if (first is None or any(_ROLE_START.match(_text(line)) for line in rows[:first])
            or not _printed_flow(rows[heading+1:first],rows[heading],group_fields=True)):
        return None
    return section,rows[first-1],rows[first:]


def _numbered_opening_block(words, rows, previous, selected):
    context = _numbered_group_context(rows,previous,selected)
    if context is None:
        return False
    section,preceding,headings = context
    cursor = rows[-1][-1]['order']+1
    limit = min(len(words),cursor+_NUMBERED_SIBLING_WORDS)
    for _,line in groupby(words[cursor:limit],lambda word:round(word['bbox'][1])):
        row = list(line)
        text = _text(row)
        if _SECTION.fullmatch(text) and text.split(' ',1)[0] == str(int(section)+1):
            unbroken = _printed_rows(words,headings[0][0]['order'],row[-1]['order']+1)
            return (unbroken == [*headings,row] and _flow([*headings,row],preceding)
                    and all(_matches_numbered_sibling(line,selected,code) for code,line in enumerate(headings,1)))
        if _numbered_heading(text) is None:
            return False
        headings.append(row)
    return False


def _matches_numbered_sibling(line, selected, code):
    heading = _numbered_heading(_text(line))
    return heading is not None and (heading['group'],heading['title'].casefold(),int(heading['code'])) == (
        selected['group'],selected['title'].casefold(),code)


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
    if not _flow(continuation,rows[declaration]):
        return False
    if selected := _numbered_heading(_text(rows[-1])):
        return _numbered_opening_block(words,continuation,rows[declaration],selected)
    if not _printed_flow(continuation,rows[declaration]):
        return False
    following = _next_line(words,stop)
    text = _text(following)
    return (_flow([following],rows[-1]) and (_ROLE_BODY.match(text) is not None
            or _NEXT_PARAGRAPH.match(text) is not None or _role_number(text) is not None))


def _following_role(words, role, limit):
    code = _role_number(_text(words[role['start']:role['stop']]))
    if code is None:
        return None
    for _,group in groupby(words[role['stop']:limit],lambda word:round(word['bbox'][1])):
        row = list(group)
        if row[0]['text'].casefold()!='cargo':
            continue
        if _role_number(_text(row))!=code+1:
            return None
        return row[0]['order'],row[-1]['order']+1
    return None


def _neutral_context(lines, selected_code):
    prior_role = 0
    for line in lines:
        if heading := _ROLE.fullmatch(line):
            code = int(heading['code'])
            if not prior_role<code<selected_code:
                return False
            prior_role = code
        elif general := _GENERAL_REGIME.fullmatch(line):
            if prior_role or general['secondary'] is not None:
                return False
        elif not any(form.fullmatch(line) for form in (_NEUTRAL_SECTION,_NEUTRAL_SCHEDULE,_NEUTRAL_FIELD)):
            return False
    return True


def regime_applies_to_role(words, opening, role, regime):
    """Require a complete, explicitly statutory role body through the next printed role."""
    if not role['stop']<=regime['start']<regime['stop']:
        return False
    first = opening['stop']
    following = _following_role(words,role,first+_APPLICABILITY_WORDS)
    if following is None:
        return False
    boundary,stop = following
    next_body = _next_line(words,stop)
    if _NEUTRAL_FIELD.fullmatch(_text(next_body)) is None:
        return False
    rows = _printed_rows(words,first,stop)
    if rows is None or not _flow(rows[1:]+[next_body],rows[0]):
        return False
    texts = [_text(line) for line in rows]
    if len(' '.join(texts).encode())>_APPLICABILITY_BYTES:
        return False
    starts = {line[0]['order']:index for index,line in enumerate(rows)}
    selected,statement = starts.get(role['start']),starts.get(regime['start'])
    if selected is None or statement is None or not selected<statement<len(rows)-1 or starts.get(boundary)!=len(rows)-1:
        return False
    if rows[statement][-1]['order']+1!=regime['stop'] or _ROLE_REGIME.fullmatch(texts[statement]) is None:
        return False
    # Every row outside the reviewed statement must have a complete supported form.
    return (_neutral_context(texts[:selected],_role_number(texts[selected]))
            and all(_NEUTRAL_FIELD.fullmatch(text) for text in texts[selected+1:statement]+texts[statement+1:-1]))
