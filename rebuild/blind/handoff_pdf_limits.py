"""Select a full transfer reservation for a dated attachment or legacy HTML task."""

from datetime import date
import re

from rebuild.blind.handoff_trust import edge_allowed
from rebuild.transport.spool import MAX_PUBLIC_PDF_BYTES, MAX_REVIEWED_PDF_BYTES

HTML_BYTES = 3 * 1024 * 1024
INVOCATION_BYTES = 16 * 1024 * 1024
REVIEWED_INVOCATION_BYTES = 24 * 1024 * 1024
RANGE_PDF_BYTES = 32 * 1024 * 1024
REVIEWED_PDF_SCOPES = ('institution', 'attachment')


def pdf_task(task, documents):
    """Authorize the larger PDF-only route from an already retained dated association."""
    if not isinstance(task, dict) or not isinstance(documents, dict):
        raise ValueError('Bounded handoff task and retained publication mapping required')
    identity, stamp = task.get('document_id'), task.get('date')
    if (task.get('kind') != 'document' or task.get('event') is not True or not isinstance(identity, str)
            or not re.fullmatch(r'[a-f0-9]{64}', identity) or not isinstance(stamp, str)
            or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', stamp)):
        return False
    try:
        date.fromisoformat(stamp)
    except ValueError:
        return False
    publication = documents.get(identity)
    return (isinstance(publication, dict) and publication.get('publication_id') == identity
            and publication.get('publication_date') == stamp and publication.get('candidate_kind') == 'attachment')


def _reviewed_pdf_task(task, publication, policy):
    parent, url = task['parent'], task['url']
    if not any(origin['official_url'] == url and origin['listing_url'] == parent
               for origin in publication.get('listing_origins', [])):
        return False
    return edge_allowed(policy, parent, url)['kind'] in REVIEWED_PDF_SCOPES


def reserve_task(task, documents, used, *, enabled, policy=None):
    """Reserve the complete class limit or leave the task queued for another invocation."""
    if type(used) is not int or not 0 <= used <= REVIEWED_INVOCATION_BYTES or type(enabled) is not bool:
        raise ValueError('Bounded handoff invocation budget required')
    streaming = enabled and pdf_task(task, documents)
    if streaming and policy is not None and _reviewed_pdf_task(task, documents[task['document_id']], policy):
        # Leave room for ordinary navigation before reserving one full extended transfer.
        budget, allowance = REVIEWED_INVOCATION_BYTES, MAX_REVIEWED_PDF_BYTES
    else:
        budget, allowance = INVOCATION_BYTES, MAX_PUBLIC_PDF_BYTES if streaming else HTML_BYTES
    return (allowance, streaming) if budget - used >= allowance else None
