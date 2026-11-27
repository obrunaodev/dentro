"""Verify the continuity of an opening printed under a journal-wide running masthead."""
import re

from rebuild.blind.handoff_html import dates


def edition_key(lines, city, day, page, total):
    """Return the printed edition number only for the matching city, date and physical page."""
    head = lines[:8]
    if 'diario oficial' not in head or 'municipio de ' + city not in head:
        return None
    for line in head:
        number = re.search(r'\bedicao\s+(?:n[º°o.]*\s*)?(\d+[a-z]?)\b', line)
        if (number and dates(line) == {day.isoformat()}
                and re.search(rf'\bpagina {page} de {total}\b', line)):
            return number[1]
    return None


def executive_declaration(body, issuer):
    """Bind a numbered opening to the executive named as the subject of its operative paragraph."""
    start = re.match(r'(?:a )?' + re.escape(issuer) + r', ', body)
    if not start:
        return False
    verb = re.search(r'\btorna public[oa] que (?:se encontram|estao) abertas as inscricoes para '
                     r'(?:o )?concurso publico destinado ao (?:preenchimento|provimento) (?:d[eo]s?)?\s*cargos?\b',
                     body[start.end():1200])
    if not verb:
        return False
    qualifier = body[start.end():start.end()+verb.start()]
    return not re.search(r'\b(?:prefeitura|camara municipal|em nome de|promovido pel[ao]|'
                         r'presidente|autarquia|fundacao|secretari[oa] municipal)\b|[.!?;]', qualifier)


def established_clt_post(body, city):
    """Require both the named municipal employment framework and the binding CLT provision."""
    role = re.search(r'\b(?:cargos?|empregos?)\b.{0,100}\bintegra[m]? o quadro de empregos publicos '
                     r'do municipio de ' + re.escape(city) + r'(?=[,. ])', body)
    if not role:
        return False
    return bool(re.search(r'\bregid[oa]s? pela consolidacao das leis do trabalho\s*[-–—(]\s*clt\b',
                          body[role.end():role.end()+300]))


def envelope_reference(lines, index, issuer):
    """Recognize the sender's printed form fields around an exact current-concurso reference."""
    return (any(re.fullmatch(r'modelo (?:d[oe] )?envelope(?:\s*\([^)]{1,50}\))?[:]?', line)
                for line in lines[max(0,index-4):index])
            and lines[index+1:index+2] == [issuer] and len(lines) > index+2
            and re.fullmatch(r'cargo:\s*_{3,}', lines[index+2]) is not None)
