"""Select a full transfer reservation for a dated attachment or legacy HTML task."""

from datetime import date
import re

from rebuild.evidence.spool import MAX_PUBLIC_PDF_BYTES

HTML_BYTES = 3 * 1024 * 1024
INVOCATION_BYTES = 16 * 1024 * 1024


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


def reserve_task(task, documents, remaining, *, enabled):
    """Reserve the complete class limit or leave the task queued for another invocation."""
    if type(remaining) is not int or not 0 <= remaining <= INVOCATION_BYTES or type(enabled) is not bool:
        raise ValueError('Bounded handoff invocation budget required')
    streaming = enabled and pdf_task(task, documents)
    allowance = MAX_PUBLIC_PDF_BYTES if streaming else HTML_BYTES
    return (allowance, streaming) if remaining >= allowance else None
