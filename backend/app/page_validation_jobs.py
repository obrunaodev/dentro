"""Queue and commit versioned page validation work under existing job leases."""
import json
import time

from .ingestion_routes import guard_routes
from .ingestion_storage import identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease
from .page_validation_store import retain_decision




def enqueue_validation(repo, candidate_id, policy_id, snapshot, fence, source_id):
    """Coalesce one immutable validation request and its routed durable job."""
    if not isinstance(snapshot, dict) or not isinstance(fence, dict) or not isinstance(source_id, str):
        raise ValueError('Invalid validation request')
    encoded = json.dumps(snapshot, sort_keys=True, allow_nan=False)
    key = identity({'candidate': candidate_id, 'policy': policy_id, 'snapshot': snapshot})
    with transaction(repo) as db:
        payload = {'request_id': key, 'source_id': source_id, '_ingestion_fence': fence}
        guard_routes(db, 'ingestion_validation', payload)
        db.execute('INSERT INTO page_validation_requests VALUES (?,?,?,?,1) ON CONFLICT DO NOTHING',
                   (key, candidate_id, policy_id, encoded))
        JobQueue(repo).enqueue('ingestion_validation', 'page-validation:' + key, payload, transaction=db)
    return key


def commit_validation(repo, job, expected, proposal, dependencies):
    """Commit one current decision, selection, wakeup and acknowledgement atomically."""
    if not isinstance(expected, dict) or not isinstance(proposal, dict) or not isinstance(dependencies, list):
        raise ValueError('Invalid validation completion')
    with transaction(repo) as db:
        from .page_validation_worker import require_validator
        require_validator(db)
        guard_routes(db, job['kind'], job['payload'])
        verify_lease(db, job)
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        row = db.execute('SELECT * FROM page_validation_requests WHERE id=?' + suffix,
                         (job['payload']['request_id'],)).fetchone()
        if row is None or dict(row) != expected:
            raise ValueError('Validation inputs advanced')
        snapshot = json.loads(row['snapshot'])
        candidate_row = db.execute('SELECT document_sha256,page FROM page_validation_candidates WHERE id=?', (row['candidate_id'],)).fetchone()
        if hasattr(db, 'raw'):
            slot = identity({'digest': candidate_row['document_sha256'], 'page': candidate_row['page'], 'policy': row['policy_id']})
            db.execute('SELECT pg_advisory_xact_lock(?)', (int(slot[:16], 16) - 2**63,))
        selected = db.execute('SELECT generation FROM page_validation_selections WHERE document_sha256=? AND page=? AND policy_id=?' + suffix, (candidate_row['document_sha256'], candidate_row['page'], row['policy_id'])).fetchone()
        current_generation = 0 if selected is None else selected['generation']
        if snapshot.get('selection_generation') != current_generation:
            raise ValueError('Validation selection advanced')
        decision = retain_decision(db, row['candidate_id'], row['policy_id'], dependencies,
                                   proposal['outcome'], proposal['reason'], proposal)
        candidate = db.execute('SELECT document_sha256,page FROM page_validation_candidates WHERE id=?',
                               (row['candidate_id'],)).fetchone()
        db.execute('''INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)
            ON CONFLICT(document_sha256,page,policy_id) DO UPDATE SET generation=excluded.generation,
            candidate_id=excluded.candidate_id,decision_id=excluded.decision_id''',
            (candidate['document_sha256'], candidate['page'], row['policy_id'], current_generation + 1, row['candidate_id'], decision))
        event = identity({'request': row['id'], 'generation': row['generation']})
        db.execute('INSERT INTO page_validation_outbox VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
                   (event, row['id'], row['generation'], decision))
        db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                   (int(time.time()), job['id']))
    return Acknowledged('succeeded')
