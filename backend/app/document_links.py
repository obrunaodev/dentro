"""Discover official follow-up documents after deferred PDF extraction, without broad web searches."""
import hashlib
import json
from datetime import datetime, timezone

from collectors.documents import discovered_links, read_document, permitted_url
from collectors.text_links import text_links
from .assessment import ASSESSMENT_VERSION
from .job_queue import JobQueue, verify_lease


def scan_document_links(repo, job):
    """Resume link discovery independently from the transaction that stored the validated publication."""
    payload = job.get('payload')
    if not isinstance(payload, dict) or type(payload.get('observation_id')) is not int or not isinstance(payload.get('source_id'), str):
        raise ValueError('Invalid document link discovery job')
    from .collection import configured_targets
    if payload['source_id'] not in {source['id'] for source in configured_targets(repo)}:
        return None
    with repo.connection() as db:
        verify_lease(db, job)
    observation = repo.observation(payload['observation_id'])
    if observation is None:
        return None
    count = schedule_document_links(repo, payload['source_id'], observation, observation['run_id'])
    return {'queued_document_links': count}


def schedule_document_links(repo, source_id, observation, run_id):
    """Queue only links admitted by the existing publisher and concurso authority rules."""
    if not isinstance(source_id, str) or not isinstance(observation, dict) or type(run_id) is not int:
        raise ValueError('Invalid extracted document origin')
    entries = repo.source_observations(run_id)
    origin = next(entry for entry in entries if entry['url'] == observation['url'])
    context = {**origin, 'source_authorities': list(origin.get('source_authorities', []))}
    queue = JobQueue(repo)
    count = 0
    for document in origin.get('documents', []):
        if (document.get('status') != 'extracted' or document.get('relationship') == 'unassociated'
                or document.get('media_type') == 'application/pdf' and not document.get('validation_policy')):
            continue
        literals = [{**link, 'page': page['page']} for page in document['pages'] for link in text_links(page['text'])]
        linked, _, related = discovered_links(source_id, document['url'],
            [(link['url'], link['evidence']) for link in literals], {**context, 'literal_links': literals})
        for link in [*linked, *related, *document.get('linked_documents', []), *document.get('related_pages', [])]:
            if link['url'] in {entry['url'] for entry in origin.get('documents', [])}:
                continue
            fingerprint = hashlib.sha256((source_id + document['sha256'] + link['url']).encode()).hexdigest()
            key = 'documentlink:' + fingerprint
            if queue.get(key) is None:
                queue.enqueue('document_links', key, {'observation_id': origin['id'], 'url': link['url'],
                    'discovered_from': document['url'], 'source_id': source_id}, priority=30)
                count += 1
    return count


def collect_document_link(repo, job):
    """Download an observed official child and feed it back into the normal extraction registry."""
    payload = job.get('payload')
    if (not isinstance(payload, dict) or type(payload.get('observation_id')) is not int
            or not isinstance(payload.get('source_id'), str) or not isinstance(payload.get('url'), str)
            or not isinstance(payload.get('discovered_from'), str)):
        raise ValueError('Invalid deferred document link job')
    from .collection import configured_targets
    if payload['source_id'] not in {source['id'] for source in configured_targets(repo)}:
        return None
    with repo.connection() as db:
        verify_lease(db, job)
        row = db.execute('''SELECT source_observations.payload,source_runs.checked_at,source_runs.source_id FROM source_observations
            JOIN source_runs ON source_runs.id=source_observations.run_id WHERE source_observations.rowid=?''',
            (payload['observation_id'],)).fetchone()
    if row is None:
        return None
    observation = json.loads(row['payload'])
    if row['source_id'] != payload['source_id']:
        raise ValueError('Deferred document source does not match its stored origin')
    parent = next((doc for doc in observation.get('documents', []) if doc['url'] == payload['discovered_from']), None)
    if (parent is None or parent.get('status') != 'extracted'
            or parent.get('media_type') == 'application/pdf' and not parent.get('validation_policy')):
        raise ValueError('Deferred document parent was not validated')
    observation['source_authorities'] = list(observation.get('source_authorities', []))
    literals = [{**link, 'page': page['page']} for page in parent['pages'] for link in text_links(page['text'])]
    linked, _, related = discovered_links(payload['source_id'], parent['url'],
        [(link['url'], link['evidence']) for link in literals], {**observation, 'literal_links': literals})
    observed = [*linked, *related, *parent.get('linked_documents', []), *parent.get('related_pages', [])]
    if (payload['url'] not in {link['url'] for link in observed}
            or not permitted_url(payload['source_id'], payload['url'], context=observation)):
        raise ValueError('Deferred document has no authorized publication chain')
    document = read_document(payload['source_id'], payload['url'], context=observation,
                             discovered_from=payload['discovered_from'])
    document['downloaded_at'] = datetime.now(timezone.utc).isoformat()
    document['discovered_from'] = payload['discovered_from']
    from collectors.association import document_association
    association = document_association(document, observation)
    if association is not None and association['status'] != 'matched_notice':
        document['relationship'] = 'unassociated'
    observation['documents'] = [doc for doc in observation.get('documents', []) if doc['url'] != document['url']] + [document]
    run_id = repo.record_source_run(payload['source_id'], {'source': payload['source_id'], 'status': 'partial',
        'checked_at': row['checked_at'], 'collection_mode': 'reclassification',
        'reclassified_observation_id': payload['observation_id'], 'target_version': ASSESSMENT_VERSION,
        'extraction_archive_key': document['archive_key'], 'observations': [observation]}, job_lease=job)
    return {'downloaded': 1, 'run_id': run_id}
