"""Requalify archived HTML interpretations without resetting unchanged failure budgets."""
from collectors.html_encoding import POLICY, current_encoding_receipt
from .ingestion_storage import identity
from .job_queue import JobQueue


def current_inspection(inspection):
    """Identify inspections produced with the currently supported byte-bound decoding policy."""
    if not isinstance(inspection, dict):
        return False
    evidence = inspection.get('encoding_evidence')
    return current_encoding_receipt(evidence, inspection.get('sha256'))


def request_inspection_requalification(db, repo, context, fence):
    """Queue at most one archive-only attempt for each obsolete interpretation and input."""
    inspection = context.get('inspection')
    if inspection is None or current_inspection(inspection):
        return None
    key = 'inspection_encoding:' + identity({'source': context['source_id'], 'record': context['record_key'],
        'revision': context['record_revision'], 'sha256': inspection['sha256'], 'policy': POLICY,
        'reader': context['reader_revision'], 'definition': context['definition'], 'fence': fence})
    existing = db.execute('SELECT id FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
    if existing is not None:
        return None
    return JobQueue(repo).enqueue('ingestion_inspection', key,
        {'source_id': context['source_id'], 'record_key': context['record_key'],
         'record_revision': context['record_revision'], '_ingestion_fence': fence,
         'inspection_purpose': 'container', 'encoding_requalification': {'policy': POLICY,
         'sha256': inspection['sha256'], 'archive_key': inspection['archive_key']}}, transaction=db)
