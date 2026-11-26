"""Resolve literal role and vacancy spans before asking the model to read a fact."""

from dataclasses import dataclass
import re
import unicodedata


def folded(text):
    """Normalize accents and spacing for matching, while citations retain the original bytes."""
    ascii_text = ''.join(c for c in unicodedata.normalize('NFD', text.casefold())
                         if unicodedata.category(c) != 'Mn')
    return ' '.join(ascii_text.split())


@dataclass(frozen=True)
class Question:
    field: str
    words: str
    code: str

    def mentions(self, phrase):
        match = re.search(r'(?<!\w)'+re.escape(folded(phrase))+r'(?!\w)',self.words)
        # "Analista" alone cannot prove the requested "Analista de Redes".
        return match is not None and not re.match(r'\s+(?:de|em)\s+\w+',self.words[match.end():])

    def matches_vacancy(self, row):
        if not self.code:
            return True
        requested = re.split(r'\b(?:nivel|codigo)\b', self.words)[0]
        named = re.search(r'\b(?:para (?:o |a )?|do cargo de |da funcao de |do |da )(.+)$', requested)
        if not named:
            return True
        title = named[1].strip()
        if _GRADE.fullmatch(title):
            return True
        specialist = re.split(r'\b(?:de|em)\s+',title)[-1].strip()
        terms = re.findall(r'\b\w{3,}\b',specialist)
        return all(re.search(r'\b'+term+r'\b',folded(row.quote)) for term in terms)


def specific_question(text):
    """Identify candidate facts that need role or temporal evidence before quoting."""
    words = re.sub(r'[^\w -]', ' ', folded(text))
    words = ' '.join(words.split())
    code = re.search(r'\bcodigo(?: (?:da vaga|do cargo))? ([\w.-]*\d[\w.-]*)\b', words)
    fields = []
    if re.search(r'\b(?:salarios?|remuneracao|vencimentos?|subsidios?|quanto (?:ganha|recebe))\b', words):
        fields.append('pay')
    if re.search(r'\b(?:lotacao|lotad[oa]s?|campus|local de trabalho|cidade de trabalho|'
                 r'onde (?:vou |irei |vai |pode |poderei )?trabalh\w*)\b', words):
        fields.append('place')
    if re.search(r'\binscri(?:cao|coes)\b', words) and re.search(
            r'\b(?:prazo|ate|quando|data|encerram|terminam)\b', words):
        fields.append('registration')
    if not fields:
        return None
    field = fields[0] if len(fields) == 1 else 'mixed'
    return Question(field, words, code[1] if code else '')


@dataclass(frozen=True)
class Fragment:
    basis: str
    offset: int
    quote: str


_HEAD = re.compile(r'(?im)^[ \t]*(?:fun[çc][ãâa]o|cargo|especialidade)[ \t]*:[ \t]*([^\n:]{2,150})$')
_LOCATION = re.compile(r'(?im)^[ \t]*(?:lota[çc][ãa]o|loca(?:is|l) (?:das? vagas?|de trabalho|de exerc[íi]cio))'
                       r'[ \t]*(?:\([^\n)]{1,15}\))?[ \t]*:\s*\S')
_MONEY = re.compile(r'R\$[ \t]*\d', re.I)
_PAY = re.compile(r'\b(?:salario|remuneracao|vencimento|subsidio)\b')
_GRADE = re.compile(r'\b(?:doutor(?:a|ado)?|mestre|mestrado|especialista|graduado|bacharel)\b')
_GENERIC_PAY = re.compile(r'(?:qual (?:e )?(?:o |a )?|quanto )?(?:salario|remuneracao|vencimento|subsidio)(?: base| inicial)?')


def role_value_line(text, field):
    """Recognize an explicit salary or workplace label carrying the value on the same line."""
    if field == 'pay':
        return bool(_MONEY.search(text) and _PAY.search(folded(text)))
    return field == 'place' and bool(_LOCATION.search(text))


def role_spans(text, query):
    """Give the complete matching role block to inference without crossing a sibling heading."""
    marks = list(_HEAD.finditer(text))
    generic = query.field == 'pay' and _GENERIC_PAY.fullmatch(query.words)
    for j, head in enumerate(marks):
        if not generic and not query.mentions(head[1].strip()):
            continue
        block = text[head.start():marks[j+1].start() if j+1 < len(marks) else len(text)].rstrip()
        located = any(role_value_line(line,query.field) for line in block.splitlines())
        if located and len(block) <= 2600:
            yield Fragment('role', head.start(), block)
    if generic:
        for row in re.finditer(r'(?im)^[ \t]*(?:fun[çc][ãâa]o|cargo)[ \t]*:[^\n]{1,400}[.;][^\n]{1,160}$',text):
            if role_value_line(row[0], 'pay'):
                yield Fragment('role', row.start(), row[0])


def vacancy_spans(text, query):
    """Identify the exact printed vacancy code and its wrapped table row."""
    if not query.code or not re.search(r'(?i)c[óo]digo', text) or not re.search(r'(?i)vagas?', text):
        return
    # A wrapped row may put its code on a line by itself. The following code marks a hard boundary.
    codes = list(re.finditer(r'(?im)^[ \t]{0,8}([a-z]*\d[\w-]{0,16})(?=[ \t]{2,}\S|[ \t]*$)', text))
    for j, match in enumerate(codes):
        if match[1].casefold() != query.code:
            continue
        block = text[match.start():codes[j+1].start() if j+1 < len(codes) else len(text)]
        # Wrapped text above the next code is ambiguous; stop at the first complete hours/data line.
        end = re.search(r'(?im)^.*\b\d{1,2}[ \t]*h(?:oras?)?\b[^\n]*$', block)
        if end:
            block = block[:end.end()]
        if block.strip() and len(block) <= 1200:
            yield Fragment('vacancy', match.start(), block.rstrip())


def _grades(text):
    aliases = {'doutorado': 'doutor', 'doutora': 'doutor', 'mestrado': 'mestre'}
    return {aliases.get(g,g) for g in _GRADE.findall(folded(text))}


def pay_rows(text, query, vacancy):
    """Tie one pay-table row to the requested or separately proven qualification."""
    if not vacancy or not _PAY.search(folded(text)) or not _MONEY.search(text):
        return
    grades, requested = _grades(vacancy.quote), _grades(query.words)
    if len(grades) != 1 or requested and requested != grades:
        return
    level = re.search(r'\bnivel ([ivxlcdm]+|\d+)\b', query.words)
    for row in re.finditer(r'(?m)^[^\n]*R\$[^\n]*$', text):
        line = folded(row[0])
        if (_grades(line) != grades or len(row[0]) > 600
                or level and not re.search(r'\b'+re.escape(level[1])+r'\b',line)):
            continue
        header = text[max(0, row.start()-2400):row.start()]
        if not (_PAY.search(folded(header)) and re.search(r'\b(?:tabela|titulacao|nivel)\b', folded(header))):
            continue
        yield Fragment('pay_table', row.start(), row[0].rstrip())
