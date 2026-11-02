"""Separate CPU preparation, GPU conversion and CPU validation with bounded durable handoffs."""
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil

from pypdf import PdfReader, PdfWriter

from .document_quality import POLICY_VERSION
from .job_queue import JobQueue, verify_lease
from .pdf_text import ExtractionError


class LayoutBackpressure(RuntimeError):
    """Yield preparation without spending an attempt when the downstream queue is full."""


def _root():
    root = Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'stage-spool'
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def _paths(key):
    name = hashlib.sha256(key.encode()).hexdigest()
    return _root() / (name + '.pdf'), _root() / (name + '.json.gz')


def _capacity(db):
    limit = int(os.environ.get('DENTRO_LAYOUT_QUEUE_LIMIT', '32'))
    reserve = int(os.environ.get('DENTRO_STAGE_RESERVE_BYTES', '5368709120'))
    if not 2 <= limit <= 256 or reserve < 0:
        raise ValueError('Invalid staged extraction limits')
    pending = db.execute("""SELECT COALESCE(SUM(CASE WHEN kind='document_layout' THEN 2 ELSE 1 END),0) AS count FROM worker_jobs
        WHERE kind IN ('document_layout','layout_validation') AND state IN ('queued','running','dead')""").fetchone()['count']
    if pending + 2 > limit or shutil.disk_usage(_root()).free < reserve:
        raise LayoutBackpressure('Layout queue or stage storage is full')


def check_layout_capacity(repo):
    """Check downstream capacity before a CPU worker opens another document."""
    with repo.connection() as db:
        _capacity(db)


def prepare_layout(repo, job, path, digest, versions):
    """Persist one bounded PDF batch and its GPU job without waiting for a GPU."""
    from .document_pipeline import next_page_stage
    if not isinstance(path, str) or not isinstance(versions, dict) or digest != job['payload']['archive_key'].split('/')[1]:
        raise ValueError('Invalid layout preparation')
    batch = int(os.environ.get('DENTRO_EXTRACTION_PAGE_BATCH', '4'))
    if not 1 <= batch <= 16:
        raise ValueError('Invalid layout preparation batch')
    pending = sorted(number for number, stages in versions.items() if next_page_stage(stages) == 'layout')
    if not pending:
        return
    numbers = [pending[0]]
    for number in pending[1:batch]:
        if number != numbers[-1] + 1:
            break
        numbers.append(number)
    key = f'documentlayout:2:{POLICY_VERSION}:{digest}:{numbers[0]}:{numbers[-1]}'
    queue = JobQueue(repo)
    with repo.connection() as db:
        verify_lease(db, job)
        # All preparation processes share this short admission transaction. Counting
        # without serialization could let simultaneous producers exceed the bound.
        if hasattr(db, 'raw'):
            db.execute('SELECT pg_advisory_xact_lock(74201931)')
        previous = db.execute('SELECT state FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
        if previous is not None and previous['state'] != 'cancelled':
            return
        _capacity(db)
        if os.environ.get('DENTRO_CONTEST_FIRST') != '1' and job['kind'] != 'document_resume' and db.execute("""SELECT 1 FROM worker_jobs
                WHERE kind='document_resume' AND state IN ('queued','running') LIMIT 1""").fetchone():
            raise LayoutBackpressure('GPU continuations have reserved the next preparation slot')
        prepared, _ = _paths(key)
        writer = PdfWriter()
        reader = PdfReader(path)
        for number in numbers:
            writer.add_page(reader.pages[number - 1])
        with prepared.open('wb') as stream:
            writer.write(stream)
        payload = {'archive_key': job['payload']['archive_key'], 'pages': numbers,
                   'prepared_sha256': hashlib.sha256(prepared.read_bytes()).hexdigest()}
        queue.enqueue('document_layout', key, payload, priority=job['priority'], transaction=db)


def _validate_job(job):
    from .extraction_jobs import _validate_archive_job
    _validate_archive_job(job)
    numbers = job['payload'].get('pages')
    if (not isinstance(numbers, list) or not 1 <= len(numbers) <= 16
            or any(type(number) is not int or number < 1 for number in numbers)
            or numbers != list(range(numbers[0], numbers[0] + len(numbers)))):
        raise ValueError('Invalid prepared page boundaries')
    key = job['payload'].get('layout_key', job['job_key'])
    digest = job['payload']['archive_key'].split('/')[1]
    if key != f'documentlayout:2:{POLICY_VERSION}:{digest}:{numbers[0]}:{numbers[-1]}':
        raise ValueError('Invalid prepared batch identity')
    return key, numbers


def advance_layout(repo, job):
    """Run only a prepared batch on GPU and hand its raw evidence to CPU validation."""
    from .document_stages import layout_batch
    from .document_pipeline import write_document_cache
    key, numbers = _validate_job(job)
    prepared, output = _paths(key)
    if not prepared.exists() and _checkpointed(repo, job, numbers):
        return {'layout_pages': numbers, 'already_checkpointed': True}
    body = prepared.read_bytes()
    if len(body) > 25 * 1024 * 1024 or hashlib.sha256(body).hexdigest() != job['payload']['prepared_sha256']:
        raise ExtractionError('Prepared layout PDF failed integrity verification')
    try:
        pages = layout_batch(str(prepared), 1, len(numbers))
    except (ExtractionError, ValueError, KeyError) as error:
        pages = [{'page': number, 'text': '', 'extraction_method': 'docling',
                  'layout': {'export_revision': 2}, 'stage_error': type(error).__name__,
                  'stage_detail': str(error)[:300]} for number in range(1, len(numbers) + 1)]
    if len(json.dumps(pages, ensure_ascii=False).encode()) > 40 * 1024 * 1024:
        raise ExtractionError('Layout result exceeds storage limit')
    for page, number in zip(pages, numbers):
        page['page'] = number
        # Docling provenance refers to the prepared subset; restore original PDF
        # page numbers before canonical storage or citations would point elsewhere.
        _restore_provenance(page['layout'], numbers)
    with repo.connection() as db:
        verify_lease(db, job)
        write_document_cache(output, {'pages': pages})
        JobQueue(repo).enqueue('layout_validation', key.replace('documentlayout:', 'layoutvalidation:', 1),
            {**job['payload'], 'layout_key': key}, priority=job['priority'], transaction=db)
    return {'layout_pages': numbers}


def _restore_provenance(value, numbers):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'page_no' and type(item) is int and 1 <= item <= len(numbers):
                value[key] = numbers[item - 1]
            else:
                _restore_provenance(item, numbers)
    elif isinstance(value, list):
        for item in value:
            _restore_provenance(item, numbers)


def validate_layout(repo, job):
    """Checkpoint GPU evidence on CPU and release the document for its next bounded stage."""
    from .document_pipeline import _page_versions, checkpoint_layout
    key, numbers = _validate_job(job)
    digest = job['payload']['archive_key'].split('/')[1]
    prepared, output = _paths(key)
    if not output.exists() and _checkpointed(repo, job, numbers):
        _resume_document(repo, job, digest)
        return {'validated_layout_pages': numbers, 'already_checkpointed': True}
    with gzip.open(output, 'rb') as stream:
        raw = stream.read(40 * 1024 * 1024 + 1)
    if len(raw) > 40 * 1024 * 1024:
        raise ExtractionError('Layout result exceeds storage limit')
    result = json.loads(raw)
    pages = result.get('pages') if isinstance(result, dict) else None
    if (not isinstance(pages, list) or [page.get('page') for page in pages] != numbers
            or any(not isinstance(page.get('text'), str) or not isinstance(page.get('layout'), dict) for page in pages)):
        raise ExtractionError('Invalid staged layout result')
    cache = Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'pdf-text-cache'
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (cache / (digest + '-v3.json.pipeline-lock')).open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        versions = _page_versions(repo, digest)
        checkpoint_layout(repo, job, digest, versions, pages)
        _resume_document(repo, job, digest)
    for path in (prepared, output):
        path.unlink(missing_ok=True)
    return {'validated_layout_pages': numbers}


def _checkpointed(repo, job, numbers):
    from .document_pipeline import _page_versions
    versions = _page_versions(repo, job['payload']['archive_key'].split('/')[1])
    return all(number in versions and 'layout' in versions[number]
               and versions[number]['layout'][0].get('layout', {}).get('export_revision', 0) >= 2
               for number in numbers)


def _resume_document(repo, job, digest):
    with repo.connection() as db:
        verify_lease(db, job)
        db.execute("""UPDATE extraction_documents SET status='extracted_partial'
            WHERE substr(archive_key,length(archive_key)-63,64)=? AND status='waiting_layout'""", (digest,))
        # The resume job is committed with the status update, so scheduler timing
        # or a process restart cannot strand the next CPU stage.
        scoped = db.execute('SELECT 1 FROM workspace_documents WHERE archive_key=? LIMIT 1', (job['payload']['archive_key'],)).fetchone()
        kind = 'contest_resume' if os.environ.get('DENTRO_CONTEST_FIRST') == '1' and scoped else 'document_resume'
        JobQueue(repo).enqueue(kind, 'layoutresume:' + job['job_key'],
            {'archive_key': job['payload']['archive_key']}, priority=job['priority'], transaction=db)


def quarantine_layout_failure(repo, job, reason):
    """Expose exhausted stage jobs as quarantined documents while retaining spool evidence."""
    _validate_job(job)
    if not isinstance(reason, str) or not reason:
        raise ValueError('Invalid layout failure reason')
    digest = job['payload']['archive_key'].split('/')[1]
    with repo.connection() as db:
        verify_lease(db, job)
        row = db.execute('SELECT state,validation FROM document_processing WHERE digest=?', (digest,)).fetchone()
        if row is None or row['state'] == 'validated':
            return
        validation = json.loads(row['validation'])
        validation['stage_failure'] = {'kind': job['kind'], 'job_id': job['id'], 'reason': reason}
        db.execute("UPDATE document_processing SET state='quarantined',validation=? WHERE digest=?",
                   (json.dumps(validation), digest))
        db.execute("""UPDATE extraction_documents SET status='quarantined'
            WHERE substr(archive_key,length(archive_key)-63,64)=? AND status<>'extracted'""", (digest,))
