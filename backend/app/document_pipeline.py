"""Checkpoint progressively extracted page evidence in PostgreSQL before publishing a document."""
import fcntl
import gzip
import hashlib
import json
import os
import re
from pathlib import Path
import tempfile
import time

from pypdf import PdfReader

from .document_quality import POLICY_VERSION, STAGES, page_quality
from .document_stages import layout_stage, ocr_stage, vision_stage, native_evidence
from .job_queue import verify_lease
from .pdf_text import ExtractionError, native_pdf_pages


def _record_pages(repo, job, digest, candidates):
    with repo.connection() as db:
        verify_lease(db, job)
        db.executemany('''INSERT INTO document_page_versions
            (digest,page,stage,policy_version,payload,validation,created_at) VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(digest,page,stage,policy_version) DO NOTHING''',
            [(digest, page['page'], stage, POLICY_VERSION, json.dumps(page, ensure_ascii=False),
              json.dumps(check), int(time.time())) for stage, page, check in candidates])


def _page_versions(repo, digest):
    with repo.connection() as db:
        rows = db.execute('''SELECT page,stage,payload,validation FROM document_page_versions
            WHERE digest=? AND policy_version=? ORDER BY page''', (digest, POLICY_VERSION)).fetchall()
    pages = {}
    for row in rows:
        pages.setdefault(row['page'], {})[row['stage']] = (json.loads(row['payload']), json.loads(row['validation']))
    return pages


def _record_vision_recovery(repo, job, digest, page, check, previous):
    # Retain prior failure evidence when an administrator retries an exhausted or legacy result.
    prior_page, prior_check = previous
    history_key = 'transport_failures' if prior_check.get('reason') == 'vision_retries_exhausted' else 'response_failures'
    history = [*prior_page.get(history_key, []),
               {'validation': prior_check, 'job_id': job['id']}]
    histories = {name: prior_page[name] for name in ('transport_failures', 'response_failures') if name in prior_page}
    with repo.connection() as db:
        verify_lease(db, job)
        db.execute('''UPDATE document_page_versions SET payload=?,validation=?
            WHERE digest=? AND page=? AND stage='vision' AND policy_version=?''',
            (json.dumps({**page, **histories, history_key: history}, ensure_ascii=False), json.dumps(check),
             digest, page['page'], POLICY_VERSION))


def native_state(repo, job, path, digest, total):
    """Extract native pages once, retaining blank pages and checking physical page boundaries."""
    reader = PdfReader(path)
    try:
        pages = native_pdf_pages(path)
    except ExtractionError:
        pages = []
    indexed = {page['page']: page for page in pages}
    if any(number > total for number in indexed):
        raise ExtractionError('Native extraction returned pages outside the PDF')
    candidates = []
    for number in range(1, total + 1):
        page = indexed.get(number, {'page': number, 'text': '', 'extraction_method': 'native'})
        if not page['text'].strip() and reader.pages[number - 1].get_contents() is None:
            page['blank_confirmed'] = True
        page['native_verification'] = native_evidence(reader.pages[number - 1], page['text'])
        candidates.append(('native', page, page_quality(page, 'native')))
    _record_pages(repo, job, digest, candidates)


def escalation_state(repo, job, path, digest, versions):
    """Advance each unresolved page by one stage within a bounded resumable batch."""
    batch = int(os.environ.get('DENTRO_EXTRACTION_PAGE_BATCH', '8'))
    if not 1 <= batch <= 16:
        raise ValueError('Invalid progressive extraction batch size')
    attempted = 0
    for number, stages in sorted(versions.items()):
        if any(check['accepted'] for _, check in stages.values()) or len(stages) == len(STAGES):
            continue
        stage = next(name for name in STAGES if name not in stages)
        if stage == 'vision':
            continue
        try:
            page = {'layout': layout_stage, 'ocr': ocr_stage, 'vision': vision_stage}[stage](path, number)
            check = page_quality(page, stage, stages['native'][0])
        except (ExtractionError, ValueError, KeyError) as error:
            # Deterministic parser/quality failures advance to the next engine. Network
            # failures propagate to the durable job retry policy without consuming this stage.
            page = {'page': number, 'text': '', 'extraction_method': stage}
            check = {'accepted': False, 'stage': stage, 'reason': type(error).__name__, 'detail': str(error)[:300]}
        _record_pages(repo, job, digest, [(stage, page, check)])
        attempted += 1
        if attempted == batch:
            break


def validation_state(repo, job, digest, total, byte_size):
    """Publish only accepted page versions after a second page-count and boundary check."""
    versions = _page_versions(repo, digest)
    accepted, unresolved, exhausted = [], [], []
    for number in range(1, total + 1):
        stages = versions.get(number, {})
        candidate = next((stages[stage][0] for stage in STAGES if stage in stages and stages[stage][1]['accepted']), None)
        if candidate is not None:
            stage = next(stage for stage in STAGES if stage in stages and stages[stage][1]['accepted'])
            check = page_quality(candidate, stage, stages['native'][0] if stage != 'native' else None)
            if not check['accepted']:
                raise ExtractionError('Stored page failed independent validation')
            accepted.append({**candidate, 'validation': check})
        else:
            unresolved.append(number)
            if len(stages) == len(STAGES):
                exhausted.append(number)
    waiting = unresolved and all(number in exhausted or set(STAGES[:-1]).issubset(versions[number]) for number in unresolved)
    state = ('validated' if not unresolved else 'quarantined' if unresolved == exhausted
             else 'waiting_vision' if waiting else 'processing')
    validation = {'policy_version': POLICY_VERSION, 'accepted_pages': len(accepted), 'total_pages': total,
                  'unresolved_pages': unresolved, 'exhausted_pages': exhausted,
                  'meaning': 'Automated quality checks; not a guarantee of perfect transcription.'}
    with repo.connection() as db:
        verify_lease(db, job)
        db.execute('''INSERT INTO document_processing
            (digest,policy_version,state,total_pages,byte_size,validation,updated_at) VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(digest) DO UPDATE SET policy_version=excluded.policy_version,state=excluded.state,
            total_pages=excluded.total_pages,byte_size=excluded.byte_size,
            validation=excluded.validation,updated_at=excluded.updated_at''',
            (digest, POLICY_VERSION, state, total, byte_size, json.dumps(validation), int(time.time())))
    return {'status': 'extracted' if state == 'validated' else state if state in ('quarantined', 'waiting_vision') else 'extracted_partial',
            'pages': accepted, 'validation': validation, 'engine': 'progressive', 'total_pages': total}


def write_document_cache(cache, result):
    """Atomically write a disposable text cache after canonical page evidence is committed."""
    cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=cache.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(gzip.compress(json.dumps(result, ensure_ascii=False).encode()))
        os.replace(temporary, cache)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def advance_document(repo, job, document):
    """Resume one immutable PDF under a content lock; preserve originals and rejected candidates."""
    if not isinstance(document, dict) or not isinstance(document.get('archive_key'), str) or not re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', document['archive_key']):
        raise ValueError('Invalid progressive document archive')
    key = document['archive_key']
    data = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    source = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(data / 'source-archive'))) / key
    body = source.read_bytes()
    digest = key.split('/')[1]
    if len(body) > 25 * 1024 * 1024 or not body.startswith(b'%PDF-') or hashlib.sha256(body).hexdigest() != digest:
        raise ExtractionError('Archived PDF failed integrity verification')
    total = len(PdfReader(str(source)).pages)
    if not 1 <= total <= 10000:
        raise ExtractionError('Invalid physical PDF page count')
    cache = data / 'pdf-text-cache' / (digest + '-v3.json.gz')
    cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with cache.with_suffix('.pipeline-lock').open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        versions = _page_versions(repo, digest)
        if not versions:
            native_state(repo, job, str(source), digest, total)
            # Existing layout output is reused only after checking its evidence against native text.
            if cache.exists():
                from .pdf_refresh import _read_cache
                previous = _read_cache(cache)
                native = _page_versions(repo, digest)
                reused = [('layout', page, page_quality(page, 'layout', native[page['page']]['native'][0]))
                          for page in previous['pages'] if page.get('extraction_method') == 'docling'
                          and page['page'] in native and not native[page['page']]['native'][1]['accepted']]
                if reused:
                    _record_pages(repo, job, digest, reused)
        else:
            escalation_state(repo, job, str(source), digest, versions)
        from .job_queue import JobQueue
        queue = JobQueue(repo)
        for number, stages in _page_versions(repo, digest).items():
            if (set(STAGES[:-1]).issubset(stages) and 'vision' not in stages
                    and not any(check['accepted'] for _, check in stages.values())):
                key = f'documentvision:{POLICY_VERSION}:{digest}:{number}'
                if queue.get(key) is None:
                    queue.enqueue('document_vision', key, {'archive_key': job['payload']['archive_key'], 'page': number}, priority=5)
        result = validation_state(repo, job, digest, total, len(body))
        write_document_cache(cache, result)
    return {**document, **result, 'extraction_version': 3, 'validation_policy': POLICY_VERSION}


def stored_document(repo, digest):
    """Rebuild the disposable cache from committed canonical page versions."""
    if not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest):
        raise ValueError('Invalid stored document digest')
    with repo.connection() as db:
        state = db.execute('SELECT * FROM document_processing WHERE digest=?', (digest,)).fetchone()
        if state is None:
            return None
        rows = db.execute('''SELECT page,stage,payload,validation FROM document_page_versions
            WHERE digest=? AND policy_version=? ORDER BY page''', (digest, state['policy_version'])).fetchall()
    pages = {}
    for row in rows:
        check = json.loads(row['validation'])
        if check['accepted']:
            pages.setdefault(row['page'], {**json.loads(row['payload']), 'validation': check})
    return {'status': 'extracted' if state['state'] == 'validated' else state['state'] if state['state'] in ('quarantined', 'waiting_vision') else 'extracted_partial',
            'pages': [pages[number] for number in sorted(pages)], 'validation': json.loads(state['validation']),
            'engine': 'progressive', 'total_pages': state['total_pages']}


def advance_vision(repo, job):
    """Use a separate low-concurrency queue so vision waits cannot occupy CPU extraction workers."""
    from .extraction_jobs import _validate_archive_job
    _validate_archive_job(job)
    number = job['payload'].get('page')
    if type(number) is not int or number < 1:
        raise ValueError('Invalid vision page')
    key = job['payload']['archive_key']
    digest = key.split('/')[1]
    data = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    source = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(data / 'source-archive'))) / key
    body = source.read_bytes()
    if hashlib.sha256(body).hexdigest() != digest:
        raise ExtractionError('Vision archive failed integrity verification')
    cache = data / 'pdf-text-cache' / (digest + '-v3.json.gz')
    cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with cache.with_suffix('.pipeline-lock').open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stages = _page_versions(repo, digest).get(number)
        if stages is None or not set(STAGES[:-1]).issubset(stages):
            return None
        previous = stages.get('vision')
        # Legacy malformed JSON was recorded as a terminal page result; an explicit
        # job retry must replace it, while genuine transcription rejections stay final.
        retryable_failure = previous is not None and (
            previous[1].get('reason') in ('vision_retries_exhausted', 'vision_response_retries_exhausted', 'JSONDecodeError')
            or previous[1].get('detail') == 'Invalid vision transcription')
        if previous is None or retryable_failure:
            try:
                page = vision_stage(str(source), number)
                check = page_quality(page, 'vision', stages['native'][0])
            except (ExtractionError, ValueError, KeyError) as error:
                page = {'page': number, 'text': '', 'extraction_method': 'vision'}
                check = {'accepted': False, 'stage': 'vision', 'reason': type(error).__name__, 'detail': str(error)[:300]}
            if retryable_failure:
                _record_vision_recovery(repo, job, digest, page, check, previous)
            else:
                _record_pages(repo, job, digest, [('vision', page, check)])
        result = _finish_vision(repo, job, digest, len(body), cache)
    return {'vision_page': number, 'status': result['status']}


def _finish_vision(repo, job, digest, byte_size, cache):
    with repo.connection() as db:
        state = db.execute('SELECT total_pages FROM document_processing WHERE digest=?', (digest,)).fetchone()
    result = validation_state(repo, job, digest, state['total_pages'], byte_size)
    write_document_cache(cache, result)
    with repo.connection() as db:
        verify_lease(db, job)
        status = 'quarantined' if result['status'] == 'quarantined' else 'extracted_partial'
        # Recovered quarantined documents must re-enter extraction's durable
        # classification handoff after all pages pass validation.
        db.execute('''UPDATE extraction_documents SET status=? WHERE
            substr(archive_key,length(archive_key)-63,64)=? AND status IN ('waiting_vision','quarantined') ''', (status, digest))
    return result


def quarantine_vision_failure(repo, job, reason, evidence_reason='vision_retries_exhausted'):
    """Retain an exhausted vision attempt as failed evidence instead of an endless wait state."""
    from .extraction_jobs import _validate_archive_job
    _validate_archive_job(job)
    if not isinstance(reason, str) or not reason or type(job['payload'].get('page')) is not int:
        raise ValueError('Invalid vision failure evidence')
    if evidence_reason not in ('vision_retries_exhausted', 'vision_response_retries_exhausted'):
        raise ValueError('Invalid vision failure classification')
    digest = job['payload']['archive_key'].split('/')[1]
    cache = Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'pdf-text-cache' / (digest + '-v3.json.gz')
    cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with cache.with_suffix('.pipeline-lock').open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        versions = _page_versions(repo, digest)
        if job['payload']['page'] not in versions:
            return
        with repo.connection() as db:
            state = db.execute('SELECT byte_size FROM document_processing WHERE digest=?', (digest,)).fetchone()
        page = {'page': job['payload']['page'], 'text': '', 'extraction_method': 'vision'}
        check = {'accepted': False, 'stage': 'vision', 'reason': evidence_reason, 'detail': reason}
        previous = versions[job['payload']['page']].get('vision')
        if previous is None:
            _record_pages(repo, job, digest, [('vision', page, check)])
        elif not previous[1]['accepted']:
            _record_vision_recovery(repo, job, digest, page, check, previous)
        _finish_vision(repo, job, digest, state['byte_size'], cache)
