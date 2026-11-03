"""Inspect the first PDF page on CPU without declaring the whole document processed."""
import hashlib
import json
import os
import time
from pathlib import Path

from pypdf import PdfReader
from collectors.banks import publication_kind
from collectors.association import notice_references
from .contest_workspaces import document_priority
from .pdf_text import ExtractionError, native_pdf_page
from .document_quality import page_quality
from .document_stages import native_evidence, layout_batch
from .job_queue import verify_lease


def triage_document(repo, job):
    """Retain independently checked first-page evidence; escalate layout only on CPU."""
    from .extraction_jobs import _validate_archive_job
    _validate_archive_job(job)
    key = job['payload']['archive_key']
    path = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive'))) / key
    if path.stat().st_size > 25 * 1024 * 1024 or hashlib.sha256(path.read_bytes()).hexdigest() != key.split('/')[1]:
        raise ExtractionError('Triage archive failed integrity verification')
    page, check, total = _inspect_first_page(str(path))
    result = {'page': 1, 'text': page['text'][:24000], 'check': check, 'engine': page['extraction_method'],
              'document_kind': publication_kind([page]) if check['accepted'] else 'unclassified',
              'notice_identifiers': notice_references(page['text']) if check['accepted'] else [],
              'text_truncated': len(page['text']) > 24000,
              'total_pages': total, 'meaning': 'First-page inspection only; eligibility and remaining pages are unconfirmed.'}
    _store_triage(repo, job, key, result)
    return {'triaged_archive': key, 'accepted': check['accepted'], 'inspected_pages': 1, 'total_pages': total}


def _inspect_first_page(path):
    reader = PdfReader(path)
    if not reader.pages:
        raise ExtractionError('Triage PDF has no pages')
    try:
        page = native_pdf_page(path, 1)
    except ExtractionError as error:
        page = {'page': 1, 'text': '', 'extraction_method': 'native', 'error': str(error)}
    page['native_verification'] = native_evidence(reader.pages[0], page['text'])
    check = page_quality(page, 'native')
    if not check['accepted']:
        if os.environ.get('DENTRO_LAYOUT_DEVICE', 'cpu') != 'cpu':
            raise ValueError('Initial inspection requires a CPU layout worker')
        try:
            candidate = layout_batch(path, 1, 1)[0]
            candidate_check = page_quality(candidate, 'layout', page)
        except (ExtractionError, ValueError) as error:
            candidate_check = {'accepted': False, 'reason': str(error), 'stage': 'layout'}
        if candidate_check['accepted']:
            page = candidate
        check = candidate_check
    return page, check, len(reader.pages)


def _store_triage(repo, job, key, result):
    with repo.connection() as db:
        verify_lease(db, job)
        previous = db.execute('SELECT payload FROM workspace_triage WHERE archive_key=?', (key,)).fetchone()
        if (previous is not None and result['check']['accepted']
                and json.loads(previous['payload']).get('check', {}).get('reason') == 'triage_retries_exhausted'):
            db.execute("UPDATE extraction_documents SET status='pending',updated_at=? WHERE archive_key=? AND status='quarantined'",
                       (int(time.time()), key))
        db.execute('''INSERT INTO workspace_triage VALUES (?,?,?,?) ON CONFLICT(archive_key) DO UPDATE
            SET payload=excluded.payload,status=excluded.status,updated_at=excluded.updated_at''',
            (key, json.dumps(result, ensure_ascii=False), 'inspected' if result['check']['accepted'] else 'recovery_needed', int(time.time())))
        if result['document_kind'] != 'unclassified':
            kind = 'edital' if result['document_kind'] == 'opening' else result['document_kind']
            rows = db.execute('SELECT workspace_id,url FROM workspace_documents WHERE archive_key=?', (key,)).fetchall()
            for row in rows:
                priority = document_priority({'url': row['url'], 'kind': kind})
                db.execute('UPDATE workspace_documents SET kind=?,priority=? WHERE workspace_id=? AND url=?',
                           (kind, priority, row['workspace_id'], row['url']))
