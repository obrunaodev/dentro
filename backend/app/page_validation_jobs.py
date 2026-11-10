"""Queue and commit versioned page validation work under existing job leases."""
import json
import time

from .ingestion_routes import guard_routes
from .ingestion_storage import identity, transaction
from .job_queue import Acknowledged, JobQueue, verify_lease
from .page_validation_store import retain_decision, _canonical
from .page_validation_inputs import validation_inputs


def enqueue_validation(repo, candidate_id, policy_id, snapshot, fence, source_id):
    """Coalesce one immutable validation request and its routed durable job."""
    if not isinstance(snapshot, dict) or not isinstance(fence, dict) or not isinstance(source_id, str):
        raise ValueError('Invalid validation request')
    key = identity({'candidate': candidate_id, 'policy': policy_id, 'snapshot': snapshot, 'source': source_id, 'fence': fence})
    with transaction(repo) as db:
        payload = {'request_id': key, 'source_id': source_id, '_ingestion_fence': fence}
        guard_routes(db, 'ingestion_validation', payload)
        pinned = validation_inputs(db, candidate_id, policy_id, snapshot, source_id)
        encoded = json.dumps({'input': snapshot, 'pinned': pinned}, sort_keys=True, allow_nan=False)
        db.execute('INSERT INTO page_validation_requests VALUES (?,?,?,?,1) ON CONFLICT DO NOTHING',
                   (key, candidate_id, policy_id, encoded))
        slot = identity({'digest': pinned['candidates'][0]['document_sha256'], 'page': pinned['candidates'][0]['page'], 'source': source_id})
        db.execute('''INSERT INTO page_validation_targets VALUES (?,?,1) ON CONFLICT(slot) DO UPDATE
            SET request_id=excluded.request_id,generation=page_validation_targets.generation+1
            WHERE page_validation_targets.request_id<>excluded.request_id''', (slot, key))
        if db.execute('SELECT 1 FROM worker_jobs WHERE job_key=?', ('page-validation:' + key,)).fetchone() is None:
            JobQueue(repo).enqueue('ingestion_validation', 'page-validation:' + key, payload, transaction=db)
    return key


def _lock_current_request(db, job, expected):
    persisted = db.execute('SELECT kind,payload,job_key FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
    if (persisted['kind'] != 'ingestion_validation' or json.loads(persisted['payload']) != job['payload']
            or persisted['job_key'] != 'page-validation:' + job['payload']['request_id']):
        raise ValueError('Validation job does not match durable request')
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    row = db.execute('SELECT * FROM page_validation_requests WHERE id=?' + suffix,
                     (job['payload']['request_id'],)).fetchone()
    if row is None or dict(row) != expected:
        raise ValueError('Validation inputs advanced')
    envelope = json.loads(row['snapshot'])
    request_key = identity({'candidate':row['candidate_id'], 'policy':row['policy_id'],
        'snapshot':envelope['input'], 'source':job['payload']['source_id'], 'fence':job['payload']['_ingestion_fence']})
    if request_key != row['id']:
        raise ValueError('Validation request identity changed')
    snapshot = envelope['input']
    pinned = validation_inputs(db, row['candidate_id'], row['policy_id'], snapshot, job['payload']['source_id'])
    if pinned != envelope['pinned']:
        raise ValueError('Validation evidence changed')
    slot = identity({'digest': pinned['candidates'][0]['document_sha256'], 'page': pinned['candidates'][0]['page'], 'source': job['payload']['source_id']})
    target = db.execute('SELECT request_id FROM page_validation_targets WHERE slot=?' + suffix, (slot,)).fetchone()
    if target is None or target['request_id'] != row['id']:
        raise ValueError('Validation policy or candidate superseded')
    return row, snapshot


def _lock_selection(db, row, snapshot):
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    candidate_row = db.execute('SELECT document_sha256,page FROM page_validation_candidates WHERE id=?', (row['candidate_id'],)).fetchone()
    if hasattr(db, 'raw'):
        slot = identity({'digest': candidate_row['document_sha256'], 'page': candidate_row['page'], 'policy': row['policy_id']})
        db.execute('SELECT pg_advisory_xact_lock(?)', (int(slot[:16], 16) - 2**63,))
    selected = db.execute('SELECT generation FROM page_validation_selections WHERE document_sha256=? AND page=? AND policy_id=?' + suffix, (candidate_row['document_sha256'], candidate_row['page'], row['policy_id'])).fetchone()
    current_generation = 0 if selected is None else selected['generation']
    if snapshot.get('selection_generation') != current_generation:
        raise ValueError('Validation selection advanced')
    return candidate_row, current_generation


def commit_validation(repo, job, expected, proposal, dependencies):
    """Commit one current decision, selection, wakeup and acknowledgement atomically."""
    if not isinstance(expected, dict) or not isinstance(proposal, dict) or not isinstance(dependencies, list):
        raise ValueError('Invalid validation completion')
    with transaction(repo) as db:
        from .page_validation_worker import require_validator
        require_validator(db)
        guard_routes(db, job['kind'], job['payload'])
        verify_lease(db, job)
        row, snapshot = _lock_current_request(db, job, expected)
        candidate_row, current_generation = _lock_selection(db, row, snapshot)
        required = [{'role': 'native', 'ordinal': 0, 'kind': 'candidate', 'id': snapshot['native_candidate_id']}]
        if dependencies != required:
            raise ValueError('Decision dependencies do not match pinned input')
        evidence_id = identity({'request': row['id'], 'proposal': json.loads(_canonical(proposal))})
        db.execute('INSERT INTO page_validation_evidence VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING',
            (evidence_id, candidate_row['document_sha256'], candidate_row['page'], 'cpu_validation', _canonical(proposal)))
        dependencies = [*dependencies, {'role': 'worker_evidence', 'ordinal': 0, 'kind': 'evidence', 'id': evidence_id}]
        decision = retain_decision(db, row['candidate_id'], row['policy_id'], dependencies,
                                   proposal['outcome'], proposal['reason'], proposal)
        db.execute('''INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)
            ON CONFLICT(document_sha256,page,policy_id) DO UPDATE SET generation=excluded.generation,
            candidate_id=excluded.candidate_id,decision_id=excluded.decision_id''',
            (candidate_row['document_sha256'], candidate_row['page'], row['policy_id'], current_generation + 1, row['candidate_id'], decision))
        event = identity({'request': row['id'], 'generation': row['generation']})
        db.execute('INSERT INTO page_validation_outbox VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
                   (event, row['id'], row['generation'], decision))
        db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                   (int(time.time()), job['id']))
    return Acknowledged('succeeded')
