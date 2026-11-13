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
from .document_stages import (layout_batch, ocr_stage, vision_stage, vision_batch, native_evidence,
                              VisionResponseError, VisionServiceUnavailable)
from .job_queue import verify_lease
from .page_validation_readers import required_policy, selected_pages, resolved_page, ResolvedValidation, PendingValidation
from .pdf_text import ExtractionError, native_pdf_pages


def _record_pages(repo, job, digest, candidates, replace=False):
    with repo.connection() as db:
        verify_lease(db, job)
        conflict = ('DO UPDATE SET payload=excluded.payload,validation=excluded.validation,created_at=excluded.created_at'
                    if replace else 'DO NOTHING')
        db.executemany('''INSERT INTO document_page_versions
            (digest,page,stage,policy_version,payload,validation,created_at) VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(digest,page,stage,policy_version) ''' + conflict,
            [(digest, page['page'], stage, POLICY_VERSION, json.dumps(page, ensure_ascii=False),
              json.dumps(check), int(time.time())) for stage, page, check in candidates])


def _page_versions(repo, digest, with_policy=False):
    with repo.connection() as db:
        rows = db.execute('''SELECT page,stage,payload,validation FROM document_page_versions
            WHERE digest=? AND policy_version=? ORDER BY page''', (digest, POLICY_VERSION)).fetchall()
        policy = required_policy(db,digest)
        upper = max((row['page'] for row in rows),default=0)
        meta = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',(digest,POLICY_VERSION)).fetchone()
        if meta is not None:
            upper = max(upper,meta['total_pages'])
        if policy is not None:
            maximum = db.execute('SELECT MAX(page) AS last_page FROM page_validation_selections WHERE document_sha256=? AND policy_id=?',(digest,policy)).fetchone()['last_page']
            if maximum is not None:
                upper = max(upper,maximum)
        decisions = selected_pages(db,digest,policy,1,upper) if policy is not None else None
    pages = {}
    for row in rows:
        check = json.loads(row['validation'])
        if decisions is not None:
            if (decisions.get(row['page'],{'state':'missing'})['state']=='missing'
                    or decisions[row['page']]['state']=='unresolved' and decisions[row['page']]['reason']!='independent_ocr_not_verified'):
                check = PendingValidation(accepted=False,reason='validation_decision_missing')
            else:
                check = {**check,'accepted':False}
        pages.setdefault(row['page'], {})[row['stage']] = (json.loads(row['payload']),check)
    if decisions is not None:
        for number, decision in decisions.items():
            if decision['state'] == 'accepted':
                page = resolved_page(decision)
                pages.setdefault(number,{})[decision['stage']] = (page,page['validation'])
    return (pages,policy) if with_policy else pages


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
        if not page['text'].strip() and reader.pages[number - 1].get('/Contents') is None:
            page['blank_confirmed'] = True
        page['native_verification'] = native_evidence(reader.pages[number - 1], page['text'])
        candidates.append(('native', page, page_quality(page, 'native')))
    _record_pages(repo, job, digest, candidates)


def next_page_stage(stages):
    """Select pending work, including one upgrade of incomplete legacy Markdown exports."""
    if not isinstance(stages, dict):
        raise ValueError('Invalid page stage checkpoint')
    if any(isinstance(check,PendingValidation) for _,check in stages.values()):
        return None
    if 'native' not in stages and not any(check['accepted'] and isinstance(check,ResolvedValidation) for _, check in stages.values()):
        raise ValueError('Invalid page stage checkpoint')
    if any(check['accepted'] for _, check in stages.values()):
        return None
    if ('layout' in stages and stages['layout'][1].get('reason') == 'numeric_evidence_missing'
            and stages['layout'][0].get('layout', {}).get('export_revision', 0) < 2):
        return 'layout'
    return next((name for name in STAGES if name not in stages), None)


def layout_state(repo, job, path, digest, versions, numbers):
    """Checkpoint a contiguous batch before yielding GPU admission to another consumer."""
    try:
        pages = layout_batch(path, numbers[0], numbers[-1])
    except (ExtractionError, ValueError, KeyError) as error:
        pages = [{'page': number, 'text': '', 'extraction_method': 'docling',
                  'layout': {'export_revision': 2}, 'stage_error': type(error).__name__,
                  'stage_detail': str(error)[:300]} for number in numbers]
    checkpoint_layout(repo, job, digest, versions, pages)


def checkpoint_layout(repo, job, digest, versions, pages):
    """Validate GPU candidates on CPU without discarding previous extraction evidence."""
    if not isinstance(versions, dict) or not isinstance(pages, list) or any(
            not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] not in versions for page in pages):
        raise ValueError('Invalid layout checkpoint pages')
    candidates = []
    for page in pages:
        number = page['page']
        check = page_quality(page, 'layout', versions[number]['native'][0])
        previous = versions[number].get('layout')
        if previous is not None:
            page['previous_layout'] = {'payload': previous[0], 'validation': previous[1]}
        candidates.append(('layout', page, check))
    _record_pages(repo, job, digest, candidates, replace=True)


def ocr_state(path, number, stages):
    """Compute page evidence outside the document lock so distinct OCR pages can overlap."""
    try:
        page = ocr_stage(path, number)
        check = page_quality(page, 'ocr', stages['native'][0])
    except (ExtractionError, ValueError, KeyError) as error:
        page = {'page': number, 'text': '', 'extraction_method': 'ocr'}
        check = {'accepted': False, 'stage': 'ocr', 'reason': type(error).__name__, 'detail': str(error)[:300]}
    return page, check


def escalation_state(repo, job, path, digest, versions):
    """Batch adjacent layout pages; optionally hand CPU OCR to a separate durable queue."""
    batch = int(os.environ.get('DENTRO_EXTRACTION_PAGE_BATCH', '8'))
    if not 1 <= batch <= 16:
        raise ValueError('Invalid progressive extraction batch size')
    layout = [number for number, stages in sorted(versions.items()) if next_page_stage(stages) == 'layout']
    if layout:
        numbers = [layout[0]]
        for number in layout[1:batch]:
            if number != numbers[-1] + 1:
                break
            numbers.append(number)
        layout_state(repo, job, path, digest, versions, numbers)
    elif os.environ.get('DENTRO_SEPARATE_OCR') != '1':
        numbers = [number for number, stages in sorted(versions.items()) if next_page_stage(stages) == 'ocr']
        for number in numbers[:batch]:
            page, check = ocr_state(path, number, versions[number])
            _record_pages(repo, job, digest, [('ocr', page, check)])


def _check_validation_snapshot(db, digest, policy, accepted, total):
    if required_policy(db,digest) != policy:
        raise ExtractionError('Required validation policy advanced')
    if policy is not None:
        current = selected_pages(db,digest,policy,1,total)
        for page in accepted:
            selection = current.get(page['page'])
            if selection is None or selection['state'] != 'accepted' or selection['decision_id'] != page['validation']['decision_id']:
                raise ExtractionError('Validation selection advanced')


def validation_state(repo, job, digest, total, byte_size):
    """Publish only accepted page versions after a second page-count and boundary check."""
    if type(total) is not int or not 1 <= total <= 10000 or type(byte_size) is not int or byte_size < 1:
        raise ValueError('Invalid physical document bounds')
    versions, policy = _page_versions(repo, digest, with_policy=True)
    if any(number < 1 or number > total for number in versions):
        raise ExtractionError('Stored page exceeds physical page count')
    accepted, unresolved, exhausted = [], [], []
    for number in range(1, total + 1):
        stages = versions.get(number, {})
        candidate = next((stages[stage][0] for stage in STAGES if stage in stages and stages[stage][1]['accepted']), None)
        if candidate is not None:
            stage = next(stage for stage in STAGES if stage in stages and stages[stage][1]['accepted'])
            check = stages[stage][1] if policy is not None else page_quality(candidate, stage, stages['native'][0] if stage != 'native' else None)
            if not check['accepted']:
                raise ExtractionError('Stored page failed independent validation')
            if 'document_bounds' in check and (check['document_bounds']['total_pages'] != total or check['document_bounds']['bytes'] != byte_size):
                raise ExtractionError('Physical document bounds conflict')
            accepted.append({**candidate, 'validation': check})
        else:
            unresolved.append(number)
            if len(stages) == len(STAGES) and not any(isinstance(check,PendingValidation) for _,check in stages.values()) and next_page_stage(stages) is None:
                exhausted.append(number)
    waiting = unresolved and all(number in exhausted or 'native' in versions.get(number,{}) and next_page_stage(versions[number]) == 'vision' for number in unresolved)
    state = ('validated' if not unresolved else 'quarantined' if unresolved == exhausted
             else 'waiting_vision' if waiting else 'processing')
    validation = {'policy_version': POLICY_VERSION, 'accepted_pages': len(accepted), 'total_pages': total,
                  'unresolved_pages': unresolved, 'exhausted_pages': exhausted,
                  'meaning': 'Automated quality checks; not a guarantee of perfect transcription.'}
    if policy is not None:
        validation['validation_policy_id'] = policy
    with repo.connection() as db:
        verify_lease(db, job)
        _check_validation_snapshot(db,digest,policy,accepted,total)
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


def _reuse_validated_document(repo, job, document, data, digest):
    with repo.connection() as db:
        policy=required_policy(db,digest)
        if policy is None:
            return None
        meta=db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                        (digest,POLICY_VERSION)).fetchone()
        if meta is None:
            return None
        if type(meta['total_pages']) is not int or not 1 <= meta['total_pages'] <= 10000:
            raise ExtractionError('Invalid physical document bounds')
        pages=selected_pages(db,digest,policy,1,meta['total_pages'])
        if len(pages) != meta['total_pages'] or any(page['state'] != 'accepted' or 'document_bounds' not in page for page in pages.values()):
            return None
        bounds=next(iter(pages.values()))['document_bounds']
        if bounds['total_pages'] != meta['total_pages'] or any(page['document_bounds'] != bounds for page in pages.values()):
            raise ExtractionError('Physical document bounds conflict')
    cache=data / 'pdf-text-cache' / (digest+'-v3.json.gz')
    cache.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with cache.with_suffix('.pipeline-lock').open('a+b') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        result=validation_state(repo,job,digest,meta['total_pages'],bounds['bytes'])
        if result['status'] != 'extracted':
            return None
        write_document_cache(cache,result)
    return {**document,**result,'extraction_version':3,'validation_policy':POLICY_VERSION,
            'waiting_for_ocr':False,'waiting_for_layout':False}


def advance_document(repo, job, document):
    """Resume one immutable PDF under a content lock; preserve originals and rejected candidates."""
    if not isinstance(document, dict) or not isinstance(document.get('archive_key'), str) or not re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', document['archive_key']):
        raise ValueError('Invalid progressive document archive')
    key = document['archive_key']
    data = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    digest = key.split('/')[1]
    reused = _reuse_validated_document(repo,job,document,data,digest)
    if reused is not None:
        return reused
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
        elif os.environ.get('DENTRO_STAGED_LAYOUT') != '1':
            escalation_state(repo, job, str(source), digest, versions)
        versions = _page_versions(repo, digest)
        if os.environ.get('DENTRO_STAGED_LAYOUT') == '1':
            from .layout_jobs import prepare_layout
            prepare_layout(repo, job, str(source), digest, versions)
        queue_page_stages(repo, job, digest, versions)
        result = validation_state(repo, job, digest, total, len(body))
        write_document_cache(cache, result)
        waiting_ocr = (os.environ.get('DENTRO_SEPARATE_OCR') == '1'
                       and any(next_page_stage(stages) == 'ocr' for stages in versions.values())
                       and not any(next_page_stage(stages) == 'layout' for stages in versions.values()))
        waiting_layout = (os.environ.get('DENTRO_STAGED_LAYOUT') == '1'
                          and any(next_page_stage(stages) == 'layout' for stages in versions.values()))
        if waiting_layout:
            with repo.connection() as db:
                verify_lease(db, job)
                db.execute("UPDATE extraction_documents SET status='waiting_layout' WHERE archive_key=?", (key,))
    return {**document, **result, 'extraction_version': 3, 'validation_policy': POLICY_VERSION,
            'waiting_for_ocr': waiting_ocr, 'waiting_for_layout': waiting_layout}


def queue_page_stages(repo, job, digest, versions):
    """Persist independent OCR and vision work only after its preceding stage finishes."""
    from .job_queue import JobQueue
    if not isinstance(versions, dict) or not isinstance(digest, str):
        raise ValueError('Invalid page stage queue')
    queue = JobQueue(repo)
    vision = []
    for number, stages in versions.items():
        stage = next_page_stage(stages)
        if stage is None and _vision_stage_pending(stages):
            stage = 'vision'
        if stage != 'vision' and not (stage == 'ocr' and os.environ.get('DENTRO_SEPARATE_OCR') == '1'):
            continue
        if stage == 'vision':
            vision.append(number)
            continue
        key = f'document{stage}:{POLICY_VERSION}:{digest}:{number}'
        previous = queue.get(key)
        if previous is None or previous['state'] == 'cancelled':
            queue.enqueue('document_' + stage, key, {'archive_key': job['payload']['archive_key'], 'page': number}, priority=5)
    _queue_vision_pages(repo, job, digest, versions, vision)


def _queue_vision_pages(repo, job, digest, versions, vision):
    from .job_queue import JobQueue
    if os.environ.get('DENTRO_AGENT_ENABLED', '1') != '1':
        return
    queue = JobQueue(repo)
    batch = int(os.environ.get('DENTRO_VISION_BATCH_PAGES', '1'))
    if batch not in (1, 2):
        raise ValueError('Invalid vision page batch size')
    with repo.connection() as db:
        jobs = db.execute("SELECT payload FROM worker_jobs WHERE job_key LIKE ? AND state<>'cancelled'",
                          (f'documentvision:{POLICY_VERSION}:{digest}:%',)).fetchall()
    covered = set()
    for row in jobs:
        payload = json.loads(row['payload'])
        covered.update(payload['pages'] if 'pages' in payload else [payload['page']])
    pending = sorted(set(vision) - covered)
    for offset in range(0, len(pending), batch):
        numbers = pending[offset:offset + batch]
        if len(numbers) < batch and any(next_page_stage(stages) in ('layout', 'ocr') for stages in versions.values()):
            # Let the next CPU result fill the pair rather than enqueueing a single
            # request immediately and losing all inference model reuse.
            break
        payload = {'archive_key': job['payload']['archive_key'], 'page': numbers[0]}
        if len(numbers) > 1:
            payload['pages'] = numbers
        queue.enqueue('document_vision', f'documentvision:{POLICY_VERSION}:{digest}:{numbers[0]}', payload, priority=5)


def advance_ocr(repo, job):
    """Checkpoint one CPU OCR page and hand only remaining failures to vision."""
    from .extraction_jobs import _validate_archive_job
    _validate_archive_job(job)
    number = job['payload'].get('page')
    if type(number) is not int or number < 1:
        raise ValueError('Invalid OCR page')
    key = job['payload']['archive_key']
    digest = key.split('/')[1]
    data = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    source = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(data / 'source-archive'))) / key
    body = source.read_bytes()
    if hashlib.sha256(body).hexdigest() != digest:
        raise ExtractionError('OCR archive failed integrity verification')
    cache = data / 'pdf-text-cache' / (digest + '-v3.json.gz')
    cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    stages = _page_versions(repo, digest).get(number)
    if stages is None or next_page_stage(stages) != 'ocr':
        return None
    page, check = ocr_state(str(source), number, stages)
    with cache.with_suffix('.pipeline-lock').open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stages = _page_versions(repo, digest).get(number)
        if stages is None or next_page_stage(stages) != 'ocr':
            return None
        _record_pages(repo, job, digest, [('ocr', page, check)])
        queue_page_stages(repo, job, digest, _page_versions(repo, digest))
        result = _finish_vision(repo, job, digest, len(body), cache)
    return {'ocr_page': number, 'status': result['status']}


def stored_document(repo, digest):
    """Rebuild the disposable cache from committed canonical page versions."""
    if not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest):
        raise ValueError('Invalid stored document digest')
    with repo.connection() as db:
        policy = required_policy(db, digest)
        state = db.execute('SELECT * FROM document_processing WHERE digest=?', (digest,)).fetchone()
        if policy is not None:
            return _selected_document(db, digest, policy, state)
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


def _selected_document(db, digest, policy, state):
    meta = db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                      (digest, POLICY_VERSION)).fetchone()
    total = meta['total_pages'] if meta is not None else state['total_pages'] if state is not None else 0
    if meta is None:
        last = db.execute('SELECT MAX(page) AS page FROM page_validation_selections WHERE document_sha256=? AND policy_id=?',
                          (digest, policy)).fetchone()['page']
        if last is not None:
            total = max(total, last)
    decisions = selected_pages(db, digest, policy, 1, total)
    pages = [resolved_page(decision) for _, decision in sorted(decisions.items()) if decision['state'] == 'accepted']
    if meta is not None and any('document_bounds' in decision and decision['document_bounds']['total_pages'] != total
           for decision in decisions.values() if decision['state'] == 'accepted'):
        raise ExtractionError('Physical page count conflicts with validated document')
    validation = {'policy_version': POLICY_VERSION, 'validation_policy_id': policy,
                  'accepted_pages': len(pages), 'total_pages': total, 'total_pages_confirmed': meta is not None,
                  'unresolved_pages': [number for number in range(1,total+1)
                                       if decisions.get(number,{}).get('state') != 'accepted']}
    return {'status': 'extracted' if meta is not None and total and len(pages) == total else 'extracted_partial',
            'pages': pages, 'validation': validation, 'engine': 'progressive', 'total_pages': total}


def _vision_stage_pending(stages, verification_version=None):
    from .vision_evidence import VERIFICATION_VERSION
    if verification_version is not None and (type(verification_version) is not int or verification_version != VERIFICATION_VERSION):
        raise ValueError('Invalid vision verification revision')
    if any(isinstance(check,PendingValidation) for _,check in stages.values()):
        return False
    if not set(STAGES[:-1]).issubset(stages) or any(check['accepted'] for _, check in stages.values()):
        return False
    if next_page_stage(stages) == 'layout':
        return False
    previous = stages.get('vision')
    if (previous is not None and verification_version is not None
            and previous[0].get('verification_version', 1) < verification_version
            and previous[1].get('reason') == 'vision_not_independently_verified'):
        return True
    model = os.environ.get('DENTRO_VISION_MODEL')
    if previous is not None and model and previous[0].get('model') != model:
        return True
    return previous is None or previous[1].get('reason') in (
        'vision_retries_exhausted', 'vision_response_retries_exhausted', 'JSONDecodeError'
    ) or previous[1].get('detail') == 'Invalid vision transcription'


def advance_vision(repo, job):
    """Use a separate low-concurrency queue so vision waits cannot occupy CPU extraction workers."""
    if 'pages' in job['payload']:
        return advance_vision_batch(repo, job)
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
        if stages is None or not _vision_stage_pending(stages, job['payload'].get('verification_version')):
            return None
        previous = stages.get('vision')
        # Legacy malformed JSON was recorded as a terminal page result; an explicit
        # job retry must replace it, while genuine transcription rejections stay final.
        retryable_failure = previous is not None
        if previous is None or retryable_failure:
            try:
                parts = job['payload'].get('vision_parts', {}).get(str(number), 1)
                page = vision_stage(str(source), number, parts=parts) if parts != 1 else vision_stage(str(source), number)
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


def advance_vision_batch(repo, job):
    """Commit successful pages even when another response in the bounded batch needs retrying."""
    from .extraction_jobs import _validate_archive_job
    _validate_archive_job(job)
    numbers = job['payload']['pages']
    if (not isinstance(numbers, list) or not 1 <= len(numbers) <= 2
            or any(type(number) is not int or number < 1 for number in numbers)
            or numbers != sorted(set(numbers)) or numbers[0] != job['payload']['page']):
        raise ValueError('Invalid vision job batch')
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
        versions = _page_versions(repo, digest)
        pending = [number for number in numbers if number in versions and _vision_stage_pending(versions[number], job['payload'].get('verification_version'))]
        if not pending:
            return None
        parts = job['payload'].get('vision_parts')
        outcomes = vision_batch(str(source), pending, parts=parts) if parts else vision_batch(str(source), pending)
        errors = _checkpoint_vision_batch(repo, job, digest, versions, outcomes)
        result = _finish_vision(repo, job, digest, len(body), cache)
        if errors:
            # Infrastructure failures preserve the batch allowance; successful page
            # checkpoints prevent retranscribing them when the remaining page retries.
            raise next((error for error in errors if isinstance(error, VisionServiceUnavailable)), errors[0])
    return {'vision_pages': pending, 'status': result['status']}


def _checkpoint_vision_batch(repo, job, digest, versions, outcomes):
    errors = []
    for number, outcome in outcomes:
        if isinstance(outcome, (VisionResponseError, VisionServiceUnavailable)):
            errors.append(outcome)
            continue
        check = page_quality(outcome, 'vision', versions[number]['native'][0])
        previous = versions[number].get('vision')
        if previous is None:
            _record_pages(repo, job, digest, [('vision', outcome, check)])
        else:
            _record_vision_recovery(repo, job, digest, outcome, check, previous)
    return errors


def _finish_vision(repo, job, digest, byte_size, cache):
    with repo.connection() as db:
        state = db.execute('SELECT total_pages FROM document_processing WHERE digest=?', (digest,)).fetchone()
    result = validation_state(repo, job, digest, state['total_pages'], byte_size)
    write_document_cache(cache, result)
    if os.environ.get('DENTRO_PROGRESSIVE_PUBLICATION') == '1':
        from .document_facts import request_document_facts
        request_document_facts(repo, job, job['payload']['archive_key'], result)
    with repo.connection() as db:
        verify_lease(db, job)
        versions = _page_versions(repo, digest)
        waiting_ocr = (os.environ.get('DENTRO_SEPARATE_OCR') == '1'
                       and any(next_page_stage(stages) == 'ocr' for stages in versions.values()))
        status = 'quarantined' if result['status'] == 'quarantined' else 'waiting_ocr' if waiting_ocr else 'extracted_partial'
        # Recovered quarantined documents must re-enter extraction's durable
        # classification handoff after all pages pass validation.
        db.execute('''UPDATE extraction_documents SET status=? WHERE
            substr(archive_key,length(archive_key)-63,64)=? AND status IN ('waiting_vision','waiting_ocr','quarantined') ''', (status, digest))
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
        if not _vision_stage_pending(versions[job['payload']['page']]):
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
