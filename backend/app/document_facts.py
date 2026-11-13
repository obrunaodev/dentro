"""Coalesce classification requests as independently validated PDF pages become available."""
import hashlib
import json
import re
import time

from .assessment import ASSESSMENT_VERSION
from .document_quality import POLICY_VERSION
from .job_queue import JobQueue, verify_lease


def request_document_facts(repo, job, archive_key, document):
    """Persist changed accepted evidence and its classification handoff in one transaction."""
    if (not isinstance(archive_key, str) or not re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', archive_key)
            or not isinstance(document, dict)):
        raise ValueError('Invalid progressive classification request')
    pages = document.get('pages', [])
    if not pages:
        return
    if any(not page.get('validation', {}).get('accepted') for page in pages):
        raise ValueError('Classification requests require accepted page evidence')
    evidence = [(page['page'], hashlib.sha256(page['text'].encode()).hexdigest()) for page in pages]
    revision = hashlib.sha256(json.dumps([ASSESSMENT_VERSION, POLICY_VERSION, evidence]).encode()).hexdigest()
    with repo.connection() as db:
        verify_lease(db, job)
        # Keep the policy read fence until the request and queue handoff commit together.
        from .page_validation_readers import required_policy, selected_pages
        policy = required_policy(db, archive_key.split('/')[1])
        if policy is not None:
            decisions = selected_pages(db, archive_key.split('/')[1], policy, 1, max(p['page'] for p in pages))
            for page in pages:
                selected = decisions.get(page['page'])
                if (selected is None or selected['state'] != 'accepted'
                        or selected['candidate']['text'] != page['text']
                        or selected['decision_id'] != page['validation'].get('decision_id')
                        or selected['selection_generation'] != page['validation'].get('selection_generation')):
                    raise ValueError('Classification evidence is not the current selected validation')
            revision = hashlib.sha256(json.dumps([revision, policy,
                [(p['page'],p['validation']['decision_id'],p['validation']['selection_generation']) for p in pages]]).encode()).hexdigest()
        row = db.execute('''INSERT INTO document_fact_requests
            (archive_key,job_key,requested_revision,assessment_version,updated_at) VALUES (?,?,?,?,?)
            ON CONFLICT(archive_key) DO UPDATE SET requested_revision=excluded.requested_revision,
            assessment_version=excluded.assessment_version,job_key=excluded.job_key,updated_at=excluded.updated_at
            WHERE document_fact_requests.requested_revision<>excluded.requested_revision
            OR document_fact_requests.assessment_version<>excluded.assessment_version RETURNING archive_key''',
            (archive_key, _fact_key(archive_key), revision, ASSESSMENT_VERSION, int(time.time()))).fetchone()
        if row is not None:
            _enqueue_facts(JobQueue(repo), archive_key, db)


def _fact_key(archive_key):
    fingerprint = hashlib.sha256(archive_key.encode()).hexdigest()
    return f'documentclassify:{ASSESSMENT_VERSION}:{POLICY_VERSION}:{fingerprint}'


def _enqueue_facts(queue, archive_key, transaction=None):
    return queue.enqueue('document_classification', _fact_key(archive_key),
                         {'archive_key': archive_key}, priority=30, transaction=transaction)


def dispatch_document_facts(repo, queue):
    """Recover coalesced handoffs and seed existing accepted documents after a policy upgrade."""
    with repo.connection() as db:
        seeds = db.execute('''SELECT e.archive_key FROM extraction_documents e
            JOIN document_processing p ON p.digest=substr(e.archive_key,length(e.archive_key)-63,64)
            LEFT JOIN document_fact_requests f ON f.archive_key=e.archive_key
            WHERE e.status<>'scope_excluded' AND (f.archive_key IS NULL OR f.assessment_version<?)
            AND p.policy_version=? ORDER BY e.archive_key LIMIT 50''', (ASSESSMENT_VERSION, POLICY_VERSION)).fetchall()
        dirty = db.execute('''SELECT f.archive_key FROM document_fact_requests f
            LEFT JOIN worker_jobs j ON j.job_key=f.job_key
            WHERE (f.completed_revision IS NULL OR f.completed_revision<>f.requested_revision)
            AND (j.state IS NULL OR j.state IN ('succeeded','cancelled'))
            ORDER BY f.updated_at LIMIT 100''').fetchall()
    # Seeding itself is leased; it must never run an unbounded corpus scan inside
    # the scheduler or an HTTP request.
    for row in seeds:
        queue.enqueue('document_facts_seed', f'documentfactsseed:{ASSESSMENT_VERSION}:' + hashlib.sha256(row['archive_key'].encode()).hexdigest(),
                      {'archive_key': row['archive_key']}, priority=25)
    for row in dirty:
        key = _fact_key(row['archive_key'])
        previous = queue.get(key)
        if previous is None or previous['state'] in ('succeeded', 'cancelled'):
            _enqueue_facts(queue, row['archive_key'])


def seed_document_facts(repo, job):
    """Request a classification of retained accepted pages without repeating extraction."""
    from .document_pipeline import stored_document
    from .extraction_jobs import _validate_archive_job
    _validate_archive_job(job)
    key = job['payload']['archive_key']
    document = stored_document(repo, key.split('/')[1])
    if document is None:
        return None
    if document['pages']:
        request_document_facts(repo, job, key, document)
    else:
        # Remember that the policy inspected this archive even if every page still
        # awaits extraction; later accepted evidence replaces this empty revision.
        with repo.connection() as db:
            verify_lease(db, job)
            db.execute('''INSERT INTO document_fact_requests
                (archive_key,job_key,requested_revision,completed_revision,assessment_version,updated_at)
                VALUES (?,?,'empty','empty',?,?) ON CONFLICT(archive_key) DO UPDATE
                SET assessment_version=excluded.assessment_version,job_key=excluded.job_key''',
                (key, _fact_key(key), ASSESSMENT_VERSION, int(time.time())))
    return {'seeded_archive': key}


def publish_document_facts(repo, job):
    """Classify one evidence revision while retaining any newer request that arrives during work."""
    from .extraction_jobs import reassess_archive
    key = job['payload']['archive_key']
    with repo.connection() as db:
        verify_lease(db, job)
        request = db.execute('SELECT requested_revision,completed_revision FROM document_fact_requests WHERE archive_key=?', (key,)).fetchone()
    if request is None or request['requested_revision'] == request['completed_revision']:
        return None
    revision = request['requested_revision']
    result=reassess_archive(repo, key, job, evidence_revision=revision)
    from .job_queue import Acknowledged
    if isinstance(result,Acknowledged):return result
    with repo.connection() as db:
        verify_lease(db, job)
        current=db.execute('SELECT requested_revision FROM document_fact_requests WHERE archive_key=?',(key,)).fetchone()
        db.execute('UPDATE document_fact_requests SET completed_revision=? WHERE archive_key=?', (revision,key))
    if current['requested_revision']!=revision:
        from .document_reassessment_turn import continue_reassessment
        return continue_reassessment(repo,job,current['requested_revision'],None,'newer_evidence_pending')
    return {'classified_archive': key, 'evidence_revision': revision}
