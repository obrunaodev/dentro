"""Prove finite executive legal clauses and explicit local heading aliases without a global alias map."""
import re

from collectors.banks import normalized


def executive_qualifier(body):
    """Allow an authorization citation followed only by dated laws, never an intervening subject."""
    if not isinstance(body, str) or len(body) > 1800:
        raise ValueError('Invalid executive opening qualifier')
    number = r'n[.oº° ]*\d[\d.]*'
    dated = r'de \d{1,2} de [a-z]{4,12} de (?:19|20)\d{2}'
    law = r'(?:lei|decreto|decreto-lei) ' + number
    initial = r'tendo em vista a autorizacao por meio da portaria [a-z]{2,12} ' + number
    return re.fullmatch(initial + r',\s*' + dated + r',\s*e o disposto (?:na|no) ' + law
                        + r',\s*' + dated + r'(?:,\s*(?:e )?(?:na|no) ' + law + r',\s*' + dated + r'){0,12}'
                        + r',\s*e suas respectivas alteracoes', body.strip(' ,')) is not None


def heading_issuer_context(prefix, header, expected):
    """Bind header abbreviations only to the same act's uppercase employer and cargo headings."""
    if not isinstance(prefix, str) or not isinstance(expected, str) or header is not None and not isinstance(header, str):
        raise ValueError('Invalid same-act heading context')
    text = ' '.join(prefix.split())
    if len(text) > 1200 or not text or any(char.islower() for char in text) or header is None:
        return None
    employer = re.escape(normalized(expected))
    match = re.fullmatch(employer + r'\s*\((?P<employer>[a-z][a-z0-9-]{1,19})\)\s+'
                         r'concurso publico para [^():]{1,350}\bcargos? de [^():]{1,300}'
                         r'\((?P<cargo>[a-z][a-z0-9-]{1,19})\)', normalized(text))
    if match is None:
        return None
    parts = [part.strip() for part in re.split(r'\s*[-–—]\s*', normalized(header))]
    if parts != [match['employer'], match['cargo']]:
        return None
    return {'passage': prefix.strip(), 'employer_alias': match['employer'], 'cargo_alias': match['cargo']}


def executive_statement_prefix(text):
    """Allow blank space or an explicit edition-update note before the act's own declaration."""
    if not isinstance(text, str) or len(text) > 1000:
        raise ValueError('Invalid executive declaration prefix')
    folded = ' '.join(normalized(text).split())
    if not folded:
        return True
    match = re.fullmatch(r'versao atualizada conforme retificacao divulgada por meio do (edital .+)\.', folded)
    if match is None:
        return False
    from .ingestion_opening_header import dated_notice_header
    return dated_notice_header(match[1]) is not None
