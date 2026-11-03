"""Release failed processing dependencies without discarding evidence or resetting retries."""
import json
import re
import time

from .job_queue import JobQueue, verify_lease

KINDS = ('document_layout', 'layout_validation', 'document_ocr', 'document_vision',
         'extraction', 'catalog_extraction', 'contest_extraction', 'document_resume', 'contest_resume', 'document_triage')
STAGES = {'document_layout': 'layout', 'layout_validation': 'layout',
          'document_ocr': 'ocr', 'document_vision': 'vision'}


def enqueue_recovery(queue, db, failed, now):
    """Commit a failure's recovery handoff in the transaction that exhausts its lease."""
    if not isinstance(failed, dict) or type(now) is not int:
        raise ValueError('Invalid exhausted processing job')
    if failed['kind'] not in KINDS:
        return
    token = failed.get('lease_token') or 'legacy'
    key = f"processingrecovery:{failed['id']}:{now}:{token}"
    queue.enqueue('processing_recovery', key,
                  {'failed_job_id': failed['id'], 'failed_at': now}, priority=90, transaction=db)


def backfill_recovery(repo, queue):
    """Schedule bounded recovery for exhausted jobs from older worker versions."""
    with repo.connection() as db:
        slots = ','.join('?' for _ in KINDS)
        rows = db.execute(f'''SELECT j.* FROM worker_jobs j WHERE j.state='dead' AND j.kind IN ({slots})
            AND NOT EXISTS (SELECT 1 FROM worker_jobs r WHERE r.kind='processing_recovery'
                AND r.job_key='processingrecovery:' || j.id || ':' || CAST(j.updated_at AS TEXT) || ':legacy')
            ORDER BY j.updated_at,j.id LIMIT 100''', KINDS).fetchall()
        for row in rows:
            enqueue_recovery(queue, db, dict(row), row['updated_at'])
    return len(rows)


def recover_processing(repo, job):
    """Quarantine an unresolved exhausted dependency while preserving accepted page checkpoints."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid processing recovery job')
    failed_id = job['payload'].get('failed_job_id')
    if not isinstance(failed_id, str) or not failed_id:
        raise ValueError('Invalid exhausted job identity')
    with repo.connection() as db:
        # Match queue.finish's lock order: original job, then recovery job.
        locking = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        if not hasattr(db, 'raw'):
            db.execute('BEGIN IMMEDIATE')
        failed = db.execute('SELECT * FROM worker_jobs WHERE id=?' + locking, (failed_id,)).fetchone()
        verify_lease(db, job)
        if failed is None or failed['state'] != 'dead' or failed['kind'] not in KINDS:
            return {'status': 'superseded'}
        failed = {**dict(failed), 'payload': json.loads(failed['payload'])}
        return _recover_document(repo, db, job, failed)


def _recover_document(repo, db, job, failed):
    locking = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    key = failed['payload'].get('archive_key')
    if not isinstance(key, str) or not re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', key):
        return {'status': 'no_archive'}
    document = db.execute('SELECT * FROM extraction_documents WHERE archive_key=?' + locking, (key,)).fetchone()
    if document is None or document['status'] in ('extracted', 'scope_excluded', 'quarantined'):
        return {'status': 'already_resolved'}
    digest = key.split('/')[1]
    processing = db.execute('SELECT * FROM document_processing WHERE digest=?' + locking, (digest,)).fetchone()
    revision = re.match(r'(?:documentlayout|layoutvalidation):\d+:(\d+):|documentocr:(\d+):', failed['job_key'])
    if processing is not None and revision is not None and int(next(value for value in revision.groups() if value)) != processing['policy_version']:
        return {'status': 'superseded'}
    if processing is not None and (processing['state'] == 'validated' or _checkpointed(db, failed, processing)):
        _resume_checkpoint(repo, db, job, key)
        return {'status': 'checkpointed'}
    if failed['kind'] == 'document_triage' and db.execute('SELECT 1 FROM workspace_triage WHERE archive_key=?', (key,)).fetchone():
        return {'status': 'checkpointed'}
    if failed['kind'] == 'document_triage':
        _failed_triage(db, failed, key)
    elif failed['kind'] not in STAGES and failed['job_key'] != document['job_key'] and failed['kind'] not in ('document_resume', 'contest_resume'):
        return {'status': 'superseded'}
    _quarantine(db, failed, document, processing, digest)
    return {'status': 'quarantined', 'archive_key': key}


def _checkpointed(db, failed, processing):
    stage = STAGES.get(failed['kind'])
    if stage is None:
        return False
    payload = failed['payload']
    numbers = payload.get('pages', [payload.get('page')])
    if not isinstance(numbers, list) or not numbers or any(type(n) is not int or n < 1 for n in numbers):
        raise ValueError('Invalid exhausted page boundaries')
    slots = ','.join('?' for _ in numbers)
    rows = db.execute(f'''SELECT page,stage,validation FROM document_page_versions
        WHERE digest=? AND policy_version=? AND page IN ({slots})''',
        (processing['digest'], processing['policy_version'], *numbers)).fetchall()
    # A worker may die after committing its result and durable downstream handoff.
    done = {row['page'] for row in rows if row['stage'] == stage or json.loads(row['validation'])['accepted']}
    return set(numbers).issubset(done)


def _quarantine(db, failed, document, processing, digest):
    now = int(time.time())
    failure = {'kind': failed['kind'], 'job_id': failed['id'],
               'reason': failed['last_error'], 'recovered_at': now}
    if processing is not None:
        validation = json.loads(processing['validation'])
        validation['stage_failure'] = failure
        db.execute("UPDATE document_processing SET state='quarantined',validation=?,updated_at=? WHERE digest=?",
                   (json.dumps(validation), now, digest))
    db.execute("UPDATE extraction_documents SET status='quarantined',updated_at=? WHERE archive_key=?",
               (now, document['archive_key']))


def _resume_checkpoint(repo, db, recovery, key):
    scoped = db.execute('SELECT 1 FROM workspace_documents WHERE archive_key=? LIMIT 1', (key,)).fetchone()
    kind = 'contest_resume' if scoped else 'document_resume'
    JobQueue(repo).enqueue(kind, 'processingresume:' + recovery['id'],
                          {'archive_key': key}, priority=70, transaction=db)
    db.execute("UPDATE extraction_documents SET status='extracted_partial' WHERE archive_key=?", (key,))


def _failed_triage(db, failed, key):
    payload = {'page': 1, 'text': '', 'engine': 'none', 'notice_identifiers': [],
               'check': {'accepted': False, 'reason': 'triage_retries_exhausted'},
               'stage_failure': {'job_id': failed['id'], 'reason': failed['last_error']}}
    # Never overwrite a first-page inspection committed before the worker died.
    db.execute("""INSERT INTO workspace_triage VALUES (?,?,'recovery_needed',?)
        ON CONFLICT(archive_key) DO NOTHING""", (key, json.dumps(payload), int(time.time())))
