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
