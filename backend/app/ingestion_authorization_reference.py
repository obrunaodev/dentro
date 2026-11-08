"""Read literal numbered authorization orders without assuming a ministry or institution."""
import re

from .notice_details import canonical_notice_id, notice_identifier


def authorization_order_reference(text):
    """Return one unambiguous portaria number/year from slash or dated official citations."""
    if not isinstance(text, str):
        raise ValueError('Invalid authorization reference text')
    references = set()
    for match in re.finditer(r'\bportaria(?:\s+|/\s*(?=[a-z]))', text, re.I):
        # Reuse the strict Brazilian number/date grammar; never infer a year from another act.
        tail = re.split(r'\b(?:edital|portaria)\b', text[match.end():match.end() + 200], flags=re.I)[0]
        identifier = notice_identifier({'pages': [{'text': 'edital ' + tail}]})
        if identifier is not None:
            references.add(canonical_notice_id(identifier))
    return next(iter(references)) if len(references) == 1 else None
