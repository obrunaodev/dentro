"""Repair catalog classifications through fenced PostgreSQL jobs using archived evidence."""
import json
from datetime import datetime, timezone

from .assessment import ASSESSMENT_VERSION
from .job_queue import verify_lease
from .official_context import official_documents
from .pdf_refresh import refresh_pdf_text
from .observation_inputs import observation_input


def dispatch_publication_reassessment(repo, queue):
    """Queue each automatic catalog observation once per classification policy version."""
    if not callable(getattr(repo, 'connection', None)) or not callable(getattr(queue, 'enqueue', None)):
        raise ValueError('Invalid publication queue')
    with repo.connection() as db:
        reference = repo._json_field(db, 'opportunities.payload', 'observation_id')
        verification = repo._json_field(db, 'opportunities.payload', 'verification')
        version = repo._json_field(db, 'source_observations.payload', 'assessment', 'version')
        rows = db.execute(f'''SELECT DISTINCT source_observations.rowid AS observation_id FROM opportunities
            JOIN source_observations ON source_observations.rowid=CAST({reference} AS BIGINT)
            WHERE opportunities.category<>'alias' AND {verification}='automatic_evidence'
                AND COALESCE(CAST({version} AS INTEGER),0)<? ORDER BY observation_id LIMIT 50''',
                          (ASSESSMENT_VERSION,)).fetchall()
    enqueued = []
    for row in rows:
        key = f'publication:{ASSESSMENT_VERSION}:{row["observation_id"]}'
        if queue.get(key) is None:
            job = queue.enqueue('publication_reassessment', key,
                                {'observation_id': row['observation_id']}, priority=40)
            if job:
                enqueued.append(job)
    return enqueued


def reassess_publication(repo, job):
    """Reassess one persisted observation without fetching or changing its source checkpoint."""
    if (not isinstance(job, dict) or not isinstance(job.get('payload'), dict)
            or type(job['payload'].get('observation_id')) is not int or job['payload']['observation_id'] < 1):
        raise ValueError('Invalid publication reassessment job')
    if job.get('job_key') != f'publication:{ASSESSMENT_VERSION}:{job["payload"]["observation_id"]}':
        return None
    with repo.connection() as db:
        verify_lease(db, job)
        row = observation_input(db, job['payload']['observation_id'])
    if row is None:
        return None
    observation = json.loads(row['payload'])
    permitted = {document['url'] for document in official_documents([observation])}
    observation['documents'] = [refresh_pdf_text(document, repo=repo) if document['url'] in permitted else document
                                for document in observation.get('documents', [])]
    observation['related_publications'], evidence_tokens = _linked_publications(repo, job['payload']['observation_id'])
    run = repo.record_source_run(row['source_id'], {'source': row['source_id'], 'status': 'partial',
        'checked_at': row['checked_at'], 'collection_mode': 'reclassification',
        'reclassified_observation_id': job['payload']['observation_id'], 'target_version': ASSESSMENT_VERSION,
        'reprocessed_at': datetime.now(timezone.utc).isoformat(), 'observations': [observation]}, job_lease=job,
        observation_token=row['storage_token'], evidence_tokens=evidence_tokens)
    return {'reassessed_run_id': run, 'target_version': ASSESSMENT_VERSION}


def _linked_publications(repo, observation_id):
    with repo.connection() as db:
        reference = repo._json_field(db, 'payload', 'observation_id')
        rows = db.execute(f'''SELECT opportunity_id AS id FROM opportunity_evidence WHERE observation_id=?
            UNION SELECT id FROM opportunities WHERE CAST({reference} AS BIGINT)=?''',
                          (observation_id, observation_id)).fetchall()
    observations = {entry['id']: entry for row in rows for entry in repo.opportunity_observations(row['id'])}
    tokens = []
    with repo.connection() as db:
        for key in observations:
            current = observation_input(db, key)
            observations[key] = {**json.loads(current['payload']), 'id': key, 'checked_at': current['checked_at']}
            if current['storage_token'] is not None:
                tokens.append(current['storage_token'])
    ordered = sorted(observations.values(), key=lambda entry: (entry['checked_at'], entry['id']))
    result = []
    # Each document retains the original publication root and authority evidence. A linked
    # observation is only a candidate: the classifier still requires the exact edital and issuer.
    for document in official_documents(ordered):
        origin = next(entry for entry in reversed(ordered) if entry['url'] == document['observation_url'])
        document = refresh_pdf_text(document, repo=repo)
        result.append({key: origin[key] for key in ('url', 'title', 'source_authorities', 'diary_origin') if key in origin}
                      | {'documents': [document], 'origin_observation_id': origin['id']})
    return result, tuple(tokens)
