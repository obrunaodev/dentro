"""Screen official listings and identify operative clauses in acquired original acts."""

import re

from rebuild.blind.handoff_html import normalized

_CONCURSO = r'concurso publico'
_DIRECT = re.compile(r'\b(?:autorizar?|ficam? autorizad[ao]s?) (?:a )?(?:realizacao|abertura) '
                     r'(?:de|do) (?:novo )?' + _CONCURSO + r'\b')
_PREPARATION = re.compile(
    r'\b(?:autoriza|ficam? autorizad[ao]s?) a adocao d[ae]s? providencias preparatorias '
    r'(?:destinadas |necessarias )?a realizacao (?:de|do) ' + _CONCURSO + r'\b'
)
_HEADING = re.compile(r'^(?:portaria|resolucao|ato|decreto|deliberacao|decisao)\b')
_CHANGED = re.compile(r'\b(?:retifica|revoga|prorroga|torna sem efeito|suspende)\b')


def authorization_kind(text):
    """Recognize an authorization to hold a concurso or to prepare one."""
    value = normalized(text)
    if _PREPARATION.search(value):
        return 'preparation'
    if _DIRECT.search(value):
        return 'conduct'
    return None


def authorization_leads(publications):
    """Select unique prescreened leads from already qualified official listing rows."""
    seen = {}
    conflicts = set()
    for row in publications:
        identity = row['publication_id']
        if identity in seen and seen[identity] != row:
            conflicts.add(identity)
        seen[identity] = row
    for identity, row in seen.items():
        title = normalized(row['title'])
        if identity in conflicts or not _HEADING.match(title) or _CHANGED.search(title):
            continue
        kind = authorization_kind(row.get('excerpt', ''))
        if kind:
            yield {'kind': kind, 'publication': row}


def authorization_clause(text):
    """Return the original operative clause and kind from one unmistakable first article."""
    articles = list(re.finditer(r'(?:^|\n)[ \t]*art\.?[ \t]*1[º°o]?(?=\s|[.-])[ \t]*[.-]?[ \t]*(.*?)'
                                r'(?=\n[ \t]*art\.?[ \t]*[0-9]|\Z)', text, re.I | re.S))
    if len(articles) != 1:
        return None
    literal = ' '.join(articles[0][1].split())
    clause = normalized(literal)
    if (_CHANGED.search(clause)
            or not (_DIRECT.match(clause) or _PREPARATION.match(clause))):
        return None
    return authorization_kind(clause), literal


def operative_authorization(text):
    """Read the authority from an original act's first numbered article."""
    result = authorization_clause(text)
    return result[0] if result is not None else None
