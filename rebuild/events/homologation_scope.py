"""Distinguish an operative scoped homologação from a whole-concurso closure."""
import re

from rebuild.blind.handoff_html import normalized

_RESULT = r'(?:o )?resultado (?:definitivo da classificacao final|final(?: definitivo)?)'
_OPERATIVE = re.compile(r'\b(?:homologa|homologar) ' + _RESULT + r'\b')
_PARTIAL = re.compile(
    r'\b(?:parcial(?:mente)?|determinados perfis|cargos submetidos|'
    r'(?:apos a realizacao d[ae]|referente (?:a|ao|aos)) (?:fase|etapa)|'
    r'(?:apenas|somente|exclusivamente) (?:para |aos? )?(?:os )?(?:cargos|perfis|especialidades))\b'
)
_WHOLE = re.compile(r'^ do concurso publico\b.{0,200}\b(?:em sua totalidade|para todos os cargos)\b')


def homologation_scope(owned_clause):
    """Classify only an original operative clause with explicit scope."""
    if not isinstance(owned_clause, str) or len(owned_clause) > 4000:
        raise ValueError('A bounded operative clause is required')
    text = normalized(owned_clause)
    match = _OPERATIVE.search(text)
    if match is None:
        return None
    if _PARTIAL.search(text):
        return 'partial'
    return 'whole' if _WHOLE.match(text[match.end():]) else 'unresolved'
