"""Recognize dated opening-document referrals from an already qualified event page."""

import re

from rebuild.core.text import normalized
from rebuild.blind.handoff_identity import _document_evidence
from rebuild.blind.handoff_trust import edge_allowed
from rebuild.core.urls import canonical_url


_OPENING = re.compile(
    r'edital(?: d[eo] concurso publico(?: [a-z0-9 .–-]{1,100})?)?'
    r'\s+(?:n[.]?[º°o]?[.]?\s*)?0*([1-9][0-9]{0,5})\s*/\s*(20[0-9]{2})'
)
_CONSOLIDATED = re.compile(r'edital\s*\(retificado em \d{2}/\d{2}/20\d{2}\)')


def opening_referral(row, listing_url, policy):
    """Extract a dated referral; the PDF still needs opening and issuer verification."""
    if (row['chrome'] or row['next'] or not row['date'] or row['ambiguous_date']
            or row['date_error']):
        return None
    caption = normalized(row['caption'])
    opening = _OPENING.fullmatch(caption)
    if not opening and not _CONSOLIDATED.fullmatch(caption):
        return None
    url = canonical_url(row['href'], listing_url)
    target = edge_allowed(policy, listing_url, url)
    if target['kind'] == 'restricted' or not _document_evidence(row, url, target):
        return None
    return {'url': url, 'published_on': row['date'], 'declared_identifier': '/'.join(opening.groups()) if opening else None,
            'kind': 'opening_referral' if opening else 'consolidated_opening_referral'}
