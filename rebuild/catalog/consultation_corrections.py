"""Select operative Portuguese correction clauses while excluding the replaced reading."""

import re

if __package__:
    from .consultation_fields import Fragment, folded, role_spans, role_value_line
else:
    from consultation_fields import Fragment, folded, role_spans, role_value_line


_MARKER = re.compile(r'(?im)^[ \t]*(onde se l[eê]|leia[- ]se)[ \t]*:?[ \t]*(?:$|(?=\S))')
_SECTION = re.compile(r'(?im)^[ \t]*[IVXLCDM]+[ \t]*[–—-][ \t]+')
_PARAGRAPH = re.compile(r'(?ms)\S.*?(?=\n[ \t]*\n|\Z)')
_PLACE = re.compile(r'\b(?:lotacao|lotadas?|lotados?|local(?:is)? de (?:trabalho|exercicio))\b')
_MONEY = re.compile(r'\b(?:salario|remuneracao|vencimento|subsidio)\b')
_CHANGED = re.compile(r'\b(?:prorrog\w*|suspend\w*|suspens\w*|cancel\w*|alterad[ao]s?|substitu\w*)\b')
_EXEMPT = re.compile(r'\b(?:isencao|recurso|boleto|atendimento especial|nome social|taxa|anulacao)\b')


def _registration(paragraph):
    plain = folded(paragraph)
    return (re.search(r'\binscric(?:ao|oes)\b', plain) and not _EXEMPT.search(plain)
            and re.search(r'\b(?:ate|encerr\w*|termin\w*|das\s+\d.{0,80}?\bas\s+\d)', plain)
            and re.search(r'\d', plain)
            and re.search(r'\b(?:abert[ao]s?|periodo|prazo|realizadas?|encerr\w*)\b', plain))


def opening_periods(text):
    """Return formal registration periods, each bound to its exact archive offset."""
    for p in _PARAGRAPH.finditer(text):
        if len(p[0]) <= 1100 and _registration(p[0]):
            yield Fragment('deadline', p.start(), p[0].rstrip())


def _marked_spans(text, query):
    markers = list(_MARKER.finditer(text))
    for j, marker in enumerate(markers):
        if not folded(marker[1]).startswith('leia'):
            continue
        end = markers[j+1].start() if j+1 < len(markers) else len(text)
        following = _SECTION.search(text, marker.end(), end)
        section = text[marker.end():following.start() if following else end]
        if query.field == 'registration':
            spans = opening_periods(section)
        else:
            spans = list(role_spans(section, query))
            intro = list(_SECTION.finditer(text,0,marker.start()))
            context = text[intro[-1].start() if intro else 0:marker.start()]
            explicit_scope = re.compile(r'\b(?:para (?:o|a|os|as) (?:cargo|funcao|especialidade)|codigo (?:da vaga )?\w*\d)')
            if query.field == 'place' and not spans and not explicit_scope.search(folded(context+section)):
                # General lotação applies across the edital only with an explicit collective subject.
                spans = [Fragment('place', p.start(), p[0].rstrip()) for p in _PARAGRAPH.finditer(section)
                         if len(p[0]) <= 1000 and _PLACE.search(folded(p[0]))
                         and re.search(r'\b(?:as|todas as) vagas (?:oferecidas |previstas |ofertadas )?'
                                       r'(?:neste|deste|do presente) edital\b', folded(p[0]))
                         and re.search(r'\b(?:campus|municipio|cidade|lotad[ao]s? em)\b', folded(p[0]))]
        for s in spans:
            yield Fragment('correction', marker.end()+s.offset, s.quote)


def _confirmations(text):
    for p in _PARAGRAPH.finditer(text):
        if not re.search(r'\b(?:mantid[ao]s?|inalterad[ao]s?|permanec\w*)\b', folded(p[0])):
            continue
        loc = re.search(r'(?i)\b(?:inclusive[ \t]+)?a[ \t]+lota[çc][ãa]o[ \t]+(?:no|em)\s+'
                        r'(?:campus|munic[íi]pio|cidade)\s+[^,;\n.]{1,100}', p[0])
        if loc:
            yield Fragment('confirmation', p.start()+loc.start(), loc[0])


def _withdrawn_reading(text, query, changes):
    # "Onde se lê" withdraws a value even when the replacement is blank,
    # deferred or expressed in a format the reader does not recognize.
    markers = list(_MARKER.finditer(text))
    for i, old in enumerate(markers):
        if not folded(old[1]).startswith('onde'):
            continue
        new = markers[i+1] if i+1 < len(markers) else None
        previous = text[old.end():new.start() if new else len(text)]
        if query.field == 'registration':
            relevant = any(opening_periods(previous))
        else:
            relevant = any(role_value_line(line,query.field) for line in previous.splitlines())
            if query.field == 'place':
                relevant |= bool(re.search(r'\b(?:lotad[ao]s?|lotacao)\b.{0,220}\b(?:campus|municipio|cidade)\b',
                                           folded(previous)))
        if not relevant:
            continue
        if new is None or not folded(new[1]).startswith('leia'):
            return True
        end = markers[i+2].start() if i+2 < len(markers) else len(text)
        section = _SECTION.search(text,new.end(),end)
        if not any(new.end() <= s.offset < (section.start() if section else end) for s in changes):
            return True
    return False


def correction_page(text, query):
    """Return replacements, explicit confirmations and a hold for unsupported material changes."""
    changes = list(_marked_spans(text, query))
    confirms = list(_confirmations(text)) if query.field == 'place' else []
    field = {'place': _PLACE, 'pay': _MONEY, 'registration': re.compile(r'\binscric(?:oes|ao)\b')}[query.field]
    unsupported = _withdrawn_reading(text, query, changes)
    boundaries = [0, *[m.start() for m in _SECTION.finditer(text)], len(text)]
    for p in _PARAGRAPH.finditer(text):
        line = folded(p[0])
        if query.field == 'registration' and _EXEMPT.search(line):
            continue
        if (_CHANGED.search(line) and field.search(line) and not re.search(r'\b(?:mantid|inalterad|inclusive|nao tenham)', line)
                and not line.startswith(('anexo ', 'no anexo '))):
            end = next(i for i in boundaries if i > p.start())
            # An earlier supported clause cannot cancel a later suspension or a different section's change.
            if not any(p.start() <= s.offset < end for s in changes):
                unsupported = True
        if re.search(r'\b(?:substitui(?:cao|do)?|revoga(?:cao|do)?|republicacao) integral\b', line):
            unsupported = True
    return changes, confirms, unsupported
