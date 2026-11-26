"""Classify opening and amendment identities without depending on an organizer."""

import re


_AMENDMENT = re.compile(r'\b(?:retifica[cç][aã]o|republica[cç][aã]o|errata)\b', re.I)


def is_amendment(act):
    """Recognize corrections even when the publisher tags them as a generic publication."""
    identity = act['identity']
    return (identity['kind'].casefold() in ('retificacao', 'retificação', 'errata', 'republicacao', 'republicação', 'vacancy_table')
            or bool(_AMENDMENT.search(identity['identifier'])))


def is_opening(act):
    """Require an official opening classification alongside the document identity."""
    return (act['identity']['kind'].casefold() == 'edital'
            and act['lifecycle'] in ('edital_published', 'registration_open', 'registration_closed'))


def is_original_document(act):
    """Identify signed editais, their corrections, and separately published annexes."""
    identity = act['identity']
    return (is_opening(act) or is_amendment(act)
            or bool(re.match(r'^(?:edital|anexo|annex)(?:$|[\W_])', identity['kind'], re.I))
            or bool(re.match(r'^(?:anexo|annex)(?:$|[\W_])', identity['identifier'], re.I)))
