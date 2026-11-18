"""Check that an exact role citation extends to its original printed boundaries."""

import re

from rebuild.blind.handoff_html import normalized


_NEXT_FIELD = re.compile(r'^(?:(?:localidade|cargo|especialidade|area|requisitos?|atribuicoes|vagas|remuneracao|'
                         r'jornada|regime|n[.º°o]+ de vagas|[0-9]+(?:[.]| horas))\b|[0-9]{1,2}\s*\.\s*[0-9]{1,2}(?=\s|\.))')
_ROW_END = re.compile(r'(?:r\$\s*[0-9.]+,[0-9]{2}|(?:[0-9]+|-)\s+(?:[0-9]+|-)\s+[0-9]+)$',re.I)


def textual(captured,proof):
    """Require a complete printed line or set of lines for a plain-text role row."""
    text,start,end = captured['owned_pages'][proof['page']]
    words = list(re.finditer(r'\S+',text))
    first,last = words[proof['word_start']].start(),words[proof['word_end']-1].end()
    line_start = text.rfind('\n',start,first)+1
    line_end = text.find('\n',last,end)
    if (text[max(start,line_start):first].strip()
            or text[last:line_end if line_end>=0 else end].strip()):
        raise ValueError('Role citation stops inside the original printed line')
    if line_end>=0 and _ROW_END.search(text[first:last]) is None:
        following = text[line_end:end].lstrip().partition('\n')[0].strip()
        if following and not _NEXT_FIELD.match(normalized(following)):
            raise ValueError('Role citation has an unresolved printed continuation')


def _adjacent(words,first,last,left,right):
    chosen = set(range(first,last+1))
    for index in range(max(0,first-120),min(len(words),last+121)):
        x,top,xmax,_ = words[index]['bbox']
        if index not in chosen and abs(top-left[1])<=1.5 and 0<=left[0]-xmax<=14:
            return True
        if index not in chosen and abs(top-right[1])<=1.5 and 0<=x-right[2]<=14:
            return True
    return False


def geometric(captured,proof):
    """Require complete adjacent role wording in the same certified native PDF column."""
    words = captured['native_words'][proof['page']-1]
    first,last = proof['start'],proof['stop']-1
    left,right = words[first]['bbox'],words[last]['bbox']
    if _adjacent(words,first,last,left,right):
        raise ValueError('Role citation stops inside the original printed line')
    # A wrapped designation must end before a new labelled field in its printed column.
    following = [word for word in words[last+1:last+64]
                 if abs(word['bbox'][0]-left[0])<=6 and 1.5<word['bbox'][1]-right[1]<=18]
    if following:
        next_box = following[0]['bbox']
        segment = ' '.join(word['text'] for word in words[last+1:last+64]
                           if abs(word['bbox'][1]-next_box[1])<=1.5 and next_box[0]-2<=word['bbox'][0]<=next_box[0]+155)
        if not _NEXT_FIELD.match(normalized(segment)):
            raise ValueError('Role citation has an unresolved printed continuation')
